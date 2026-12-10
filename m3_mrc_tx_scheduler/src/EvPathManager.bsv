package EvPathManager;

import Assert :: *;
import ConfigReg :: *;
import FIFOF :: *;
import MrcFifos :: *;
import Vector :: *;

import CommonTypes :: *;
import MrcTxTypes :: *;
import TxTypes :: *;

typedef struct {
    Bit#(1)   valid;
    Bit#(1)   adminEnable;
    Bit#(32)  entropy;
    Bit#(2)   channel;
    Bit#(8)   pathId;
    Bit#(8)   generation;
    MrcEvState state;
} MrcEvEntry deriving(Bits, Eq, FShow);

typedef struct {
    Bit#(1)   valid;
    Bit#(1)   adminEnable;
    Bit#(32)  outerDstIp;
    Bit#(2)   localPort;
    Bit#(2)   channel;
} MrcPathEntry deriving(Bits, Eq, FShow);

typedef struct {
    Maybe#(MrcResolvedPath) selected;
    Bit#(1)                usable;
} MrcPathResolution deriving(Bits, Eq, FShow);

typedef struct {
    MrcResolvedPath path;
    Bool good;
    Bool reachable;
} CachedEvPath deriving(Bits, Eq, FShow);

interface EvPathManagerIfc;
    interface PipeIn#(MrcEvEntryConfig) entryConfigIn;
    interface PipeIn#(MrcPathTableEntry) pathConfigIn;
    interface PipeIn#(MrcEvPolicyConfig) policyConfigIn;
    interface PipeIn#(MrcPortStatusUpdate) portStatusIn;
    interface PipeIn#(MrcPathFeedback) feedbackIn;
    interface PipeOut#(MrcProbeRequest) probeOut;

    // `availableChannels` includes transient buffer availability; `allowedChannels`
    // excludes only administratively or operationally unavailable channels.
    // Returning both answers from one scan avoids duplicating the eight-entry
    // profile search for admission and NoPath reporting.
    method MrcPathResolution resolve(
        TxEvProfileId profileId,
        Bit#(4) availableChannels,
        Bit#(4) allowedChannels);
    method Action commitSelection(MrcResolvedPath path);
    method Action setAdminPortMask(Bit#(4) mask);
    method Bit#(1) updatePending;
endinterface

function Bool timeReached(Bit#(16) now, Bit#(16) deadline);
    Bit#(16) elapsed = now - deadline;
    return elapsed[15] == 0;
endfunction

module mkEvPathManager(EvPathManagerIfc);
    Vector#(32, Reg#(MrcEvEntry)) entries <- replicateM(mkReg(unpack(0)));
    Vector#(32, Reg#(MrcPathEntry)) paths <- replicateM(mkReg(unpack(0)));
    // EV_SKIP and EV_ASSUMED_BAD are mutually exclusive, so one deadline holds
    // either the skip expiry or the next probe time according to entry.state.
    Vector#(32, Reg#(Bit#(16))) stateDeadline <- replicateM(mkReg(0));
    Vector#(32, Reg#(Bool)) deadlineDue <- replicateM(mkConfigReg(False));
    Vector#(32, Reg#(Bit#(16))) sampledDeadline <- replicateM(mkConfigReg(0));
    Vector#(32, Reg#(Bit#(16))) nextProbeId <- replicateM(mkReg(0));
    Vector#(32, Reg#(Bit#(16))) incrementedProbeId <- replicateM(mkConfigReg(1));
    Vector#(32, Reg#(Bit#(16))) lastProbeId <- replicateM(mkReg(0));
    Vector#(32, Reg#(Bool)) probeOutstanding <- replicateM(mkReg(False));
    Vector#(4, Reg#(Bit#(3))) profileCursor <- replicateM(mkReg(0));
    Vector#(32, Reg#(CachedEvPath)) resolvedEntries <- replicateM(mkConfigReg(unpack(0)));
    Wire#(Bool) adminChanged <- mkDWire(False);
    Wire#(Bool) portChanged <- mkDWire(False);
    Wire#(Bool) pathChanged <- mkDWire(False);
    Wire#(Bool) entryChanged <- mkDWire(False);
    Wire#(Bool) feedbackChanged <- mkDWire(False);
    Wire#(Bool) scanChanged <- mkDWire(False);
    Reg#(Bool) resolutionDirty <- mkReg(True);

    FIFOF#(MrcEvEntryConfig) entryConfigQ <- mkMrcFIFOF(2);
    FIFOF#(MrcPathTableEntry) pathConfigQ <- mkMrcFIFOF(2);
    FIFOF#(MrcEvPolicyConfig) policyConfigQ <- mkMrcFIFOF(2);
    FIFOF#(MrcPortStatusUpdate) portStatusQ <- mkMrcFIFOF(2);
    FIFOF#(MrcPathFeedback) feedbackQ <- mkMrcFIFOF(4);
    FIFOF#(MrcProbeRequest) probeQ <- mkMrcFIFOF(4);

    Reg#(Bit#(4)) adminPortMask <- mkReg(4'hF);
    Reg#(Bit#(4)) localReachable <- mkReg(4'hF);
    Reg#(Bit#(4)) peerReachable <- mkReg(4'hF);
    Reg#(Bit#(16)) skipHoldCycles <- mkReg(16'd1024);
    Reg#(Bit#(16)) probeIntervalCycles <- mkReg(16'd4096);
    Reg#(Bit#(16)) cycleCounter <- mkReg(0);
    Reg#(Bit#(5)) scanCursor <- mkReg(0);

    rule tick;
        cycleCounter <= cycleCounter + 1;
    endrule

    rule applyPolicy (policyConfigQ.notEmpty);
        let cfg = policyConfigQ.first;
        policyConfigQ.deq;
        dynamicAssert(cfg.skipHoldCycles != 0 && cfg.skipHoldCycles[15] == 0,
            "M3 EV skip interval must be in [1, 32767]");
        dynamicAssert(cfg.probeIntervalCycles != 0 &&
                cfg.probeIntervalCycles[15] == 0,
            "M3 EV probe interval must be in [1, 32767]");
        skipHoldCycles <= cfg.skipHoldCycles;
        probeIntervalCycles <= cfg.probeIntervalCycles;
    endrule

    rule applyPortStatus (portStatusQ.notEmpty);
        let status = portStatusQ.first;
        portStatusQ.deq;
        localReachable <= status.localReachable;
        peerReachable <= status.peerReachable;
        portChanged <= True;
    endrule

    rule applyPathConfig (pathConfigQ.notEmpty);
        let cfg = pathConfigQ.first;
        pathConfigQ.deq;
        pathChanged <= True;
        dynamicAssert(cfg.pathId[7:5] == 0,
            "M3 path table id must be less than 32");
        paths[cfg.pathId[4:0]] <= MrcPathEntry {
            valid: cfg.valid,
            adminEnable: cfg.adminEnable,
            outerDstIp: cfg.outerDstIp,
            localPort: cfg.localPort,
            channel: cfg.channel
        };
    endrule

    (* descending_urgency = "applyEntryConfig, applyFeedback, scanEntry" *)
    rule applyEntryConfig (entryConfigQ.notEmpty);
        let cfg = entryConfigQ.first;
        entryConfigQ.deq;
        entryChanged <= True;
        dynamicAssert(cfg.pathId[7:5] == 0,
            "M3 EV path id must be less than 32");
        Bit#(5) flatIndex = { cfg.profileId, cfg.entryIndex };
        for (Integer i = 0; i < 32; i = i + 1) begin
            if (flatIndex == fromInteger(i)) begin
                let old = entries[i];
                entries[i] <= MrcEvEntry {
                    valid: cfg.valid,
                    adminEnable: cfg.adminEnable,
                    entropy: cfg.entropy,
                    channel: cfg.channel,
                    pathId: cfg.pathId,
                    generation: old.generation + 1,
                    state: cfg.valid == 1 && cfg.adminEnable == 1
                        ? EV_GOOD : EV_DENIED
                };
                stateDeadline[i] <= cycleCounter;
                probeOutstanding[i] <= False;
            end
        end
    endrule

    rule applyFeedback (feedbackQ.notEmpty);
        let feedback = feedbackQ.first;
        feedbackQ.deq;
        feedbackChanged <= True;
        Bit#(5) flatIndex = { feedback.profileId, feedback.entryIndex };
        for (Integer i = 0; i < 32; i = i + 1) begin
            if (flatIndex == fromInteger(i)) begin
                let entry = entries[i];
                Bool current = entry.valid == 1 &&
                    entry.generation == feedback.generation;
                Bool matchingProbe = probeOutstanding[i] &&
                    lastProbeId[i] == feedback.probeId;
                if (current && entry.adminEnable == 1 &&
                    entry.state != EV_DENIED) begin
                    case (feedback.kind)
                        EV_FB_ECN, EV_FB_SKIP_ONCE, EV_FB_TRIMMED: begin
                            entry.state = EV_SKIP;
                            entries[i] <= entry;
                            stateDeadline[i] <= cycleCounter + skipHoldCycles;
                        end
                        EV_FB_ALWAYS_SKIP, EV_FB_TIMEOUT: begin
                            entry.state = EV_ASSUMED_BAD;
                            entries[i] <= entry;
                            stateDeadline[i] <= cycleCounter;
                            probeOutstanding[i] <= False;
                        end
                        EV_FB_PROBE_GOOD: begin
                            if (matchingProbe) begin
                                entry.state = EV_GOOD;
                                entries[i] <= entry;
                                probeOutstanding[i] <= False;
                            end
                        end
                        EV_FB_PROBE_SKIP: begin
                            if (matchingProbe) begin
                                entry.state = EV_SKIP;
                                entries[i] <= entry;
                                stateDeadline[i] <= cycleCounter + skipHoldCycles;
                                probeOutstanding[i] <= False;
                            end
                        end
                        default: noAction;
                    endcase
                end
            end
        end
    endrule

    rule sampleDeadlines;
        for (Integer i = 0; i < 32; i = i + 1) begin
            deadlineDue[i] <= timeReached(cycleCounter, stateDeadline[i]);
            sampledDeadline[i] <= stateDeadline[i];
            incrementedProbeId[i] <= nextProbeId[i] + 1;
        end
    endrule

    rule scanEntry;
        Bit#(5) index = scanCursor;
        scanCursor <= scanCursor + 1;
        for (Integer i = 0; i < 32; i = i + 1) begin
            if (index == fromInteger(i)) begin
                let entry = entries[i];
                if (entry.valid == 1 && entry.adminEnable == 1 &&
                        entry.state == EV_SKIP &&
                        deadlineDue[i] && sampledDeadline[i] == stateDeadline[i]) begin
                    entry.state = EV_GOOD;
                    entries[i] <= entry;
                    scanChanged <= True;
                end else if (entry.valid == 1 && entry.adminEnable == 1 &&
                        entry.state == EV_ASSUMED_BAD && probeQ.notFull &&
                        deadlineDue[i] && sampledDeadline[i] == stateDeadline[i] &&
                        resolvedEntries[i].reachable && !resolutionDirty) begin
                    Bit#(16) probeId = nextProbeId[i];
                    probeQ.enq(MrcProbeRequest {
                        profileId: truncate(index >> 3),
                        entryIndex: truncate(index),
                        generation: entry.generation,
                        entropy: entry.entropy,
                        channel: resolvedEntries[i].path.channel,
                        probeId: probeId
                    });
                    nextProbeId[i] <= incrementedProbeId[i];
                    lastProbeId[i] <= probeId;
                    stateDeadline[i] <= cycleCounter + probeIntervalCycles;
                    probeOutstanding[i] <= True;
                end
            end
        end
    endrule

    // Resolve the 32 fixed EV slots once, ahead of packet arbitration. A table
    // update blocks admission through the following cache-refresh cycle.
    rule trackResolutionChanges;
        resolutionDirty <= adminChanged || portChanged || pathChanged ||
            entryChanged || feedbackChanged || scanChanged;
    endrule

    // Cache reads precede table writes; dirty tracking follows those writes.
    // Keeping them separate avoids a rule-order cycle that starves refresh.
    rule refreshResolvedEntries;
        Bit#(4) portMask = adminPortMask & localReachable & peerReachable;
        for (Integer i = 0; i < 32; i = i + 1) begin
            let entry = entries[i];
            let path = paths[entry.pathId[4:0]];
            Bool present = path.valid == 1;
            Bit#(2) channel = present ? path.channel : entry.channel;
            Bit#(2) localPort = present ? path.localPort : entry.channel;
            resolvedEntries[i] <= CachedEvPath {
                path: MrcResolvedPath {
                    profileId: fromInteger(i / 8),
                    entryIndex: fromInteger(i % 8),
                    generation: entry.generation,
                    entropy: entry.entropy,
                    channel: channel,
                    pathId: entry.pathId,
                    outerDstIp: present ? path.outerDstIp : 0,
                    localPort: localPort,
                    pathValid: pack(present && path.adminEnable == 1)
                },
                good: entry.valid == 1 && entry.adminEnable == 1 &&
                    entry.state == EV_GOOD &&
                    (!present || path.adminEnable == 1) && portMask[localPort] == 1,
                reachable: (!present || path.adminEnable == 1) && portMask[localPort] == 1
            };
        end
    endrule

    function MrcPathResolution findPath(
        TxEvProfileId profileId,
        Bit#(4) availableChannels,
        Bit#(4) allowedChannels);
        Vector#(4, MrcPathResolution) profiles = newVector;
        Bit#(4) portMask = adminPortMask & localReachable & peerReachable;
        for (Integer profile = 0; profile < 4; profile = profile + 1) begin
            Bit#(8) available = 0;
            Bit#(8) allowed = 0;
            for (Integer slot = 0; slot < 8; slot = slot + 1) begin
                let cached = resolvedEntries[profile * 8 + slot];
                Bit#(2) channel = cached.path.channel;
                available[slot] = pack(cached.good &&
                    (availableChannels & portMask)[channel] == 1);
                allowed[slot] = pack(cached.good &&
                    (allowedChannels & portMask)[channel] == 1);
            end
            Bit#(8) afterCursor = 0;
            for (Integer slot = 0; slot < 8; slot = slot + 1)
                afterCursor[slot] = available[slot] &
                    pack(fromInteger(slot) >= profileCursor[profile]);
            Bit#(8) candidates = afterCursor != 0 ? afterCursor : available;
            Bit#(SizeOf#(MrcResolvedPath)) selectedBits = 0;
            // One-hot parallel data selection, not eight dependent wide muxes.
            for (Integer slot = 0; slot < 8; slot = slot + 1) begin
                Bit#(8) lowerMask = fromInteger((2 ** slot) - 1);
                Bool chosen = candidates[slot] == 1 && (candidates & lowerMask) == 0;
                selectedBits = selectedBits |
                    (chosen ? pack(resolvedEntries[profile * 8 + slot].path) : 0);
            end
            profiles[profile] = MrcPathResolution {
                selected: available != 0 ? tagged Valid unpack(selectedBits) : tagged Invalid,
                usable: pack(allowed != 0)
            };
        end
        return profiles[profileId];
    endfunction

    method MrcPathResolution resolve(
        TxEvProfileId profileId,
        Bit#(4) availableChannels,
        Bit#(4) allowedChannels);
        return findPath(profileId, availableChannels, allowedChannels);
    endmethod

    method Action commitSelection(MrcResolvedPath path);
        Bit#(3) next = path.entryIndex + 1;
        case (path.profileId)
            0: profileCursor[0] <= next;
            1: profileCursor[1] <= next;
            2: profileCursor[2] <= next;
            default: profileCursor[3] <= next;
        endcase
    endmethod

    method Action setAdminPortMask(Bit#(4) mask);
        adminPortMask <= mask;
        adminChanged <= True;
    endmethod

    method Bit#(1) updatePending = pack(
        entryConfigQ.notEmpty || pathConfigQ.notEmpty ||
        policyConfigQ.notEmpty || portStatusQ.notEmpty ||
        feedbackQ.notEmpty || resolutionDirty);

    interface entryConfigIn = toPipeIn(entryConfigQ);
    interface pathConfigIn = toPipeIn(pathConfigQ);
    interface policyConfigIn = toPipeIn(policyConfigQ);
    interface portStatusIn = toPipeIn(portStatusQ);
    interface feedbackIn = toPipeIn(feedbackQ);
    interface probeOut = toPipeOut(probeQ);
endmodule

endpackage
