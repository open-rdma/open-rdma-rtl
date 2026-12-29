package MrcTxTypes;

import TxTypes :: *;

typedef enum {
    EV_GOOD,
    EV_SKIP,
    EV_DENIED,
    EV_ASSUMED_BAD
} MrcEvState deriving(Bits, Eq, FShow);

typedef enum {
    EV_FB_ECN,
    EV_FB_SKIP_ONCE,
    EV_FB_TRIMMED,
    EV_FB_ALWAYS_SKIP,
    EV_FB_TIMEOUT,
    EV_FB_PROBE_GOOD,
    EV_FB_PROBE_SKIP,
    EV_FB_CLEAN
} MrcPathFeedbackKind deriving(Bits, Eq, FShow);

// The two-level route ID is the concatenation {level0[2:0], level1[2:0]}:
// pathId = 8 * level0 + level1. The network fabric, not the MRC wire header,
// decodes these two stages; 64 logical paths share the four physical channels.
typedef Bit#(6) MrcPathId;

typedef struct {
    TxEvProfileId profileId;
    Bit#(3)       entryIndex;
    Bit#(1)       valid;
    Bit#(1)       adminEnable;
    Bit#(32)      entropy;
    Bit#(2)       channel;
    MrcPathId     pathId;
} MrcEvEntryConfig deriving(Bits, Eq, FShow);

// IPv4 Path Table entry. `outerDstIp` is the IPv4 form of the paper's SRv6
// outer destination; the control plane assigns one path-specific IPv4 DA per
// path. `localPort` is the local FTile port; `channel` is the TX channel inside
// that port. IPv4-only builds deliberately do not carry a segment list or uSID
// stack: standard SRv6/uSID requires IPv6 and is out of scope.
typedef struct {
    MrcPathId pathId;
    Bit#(32)  outerDstIp;
    Bit#(2)   localPort;
    Bit#(2)   channel;
    Bit#(1)   valid;
    Bit#(1)   adminEnable;
} MrcPathTableEntry deriving(Bits, Eq, FShow);

typedef struct {
    Bit#(16) skipHoldCycles;
    Bit#(16) probeIntervalCycles;
} MrcEvPolicyConfig deriving(Bits, Eq, FShow);

typedef struct {
    Bit#(4) localReachable;
    Bit#(4) peerReachable;
} MrcPortStatusUpdate deriving(Bits, Eq, FShow);

// Per-traffic-class wire routing. M3 keeps this in registers so that rule
// guards never have to read a descriptor FIFO head: reading the head inside a
// guard makes BSC's rule-conflict analysis collapse the start rules. The
// descriptor's own wireProfile/evProfileId must agree with this configuration.
typedef struct {
    Bit#(4)       mrcMask;
    TxEvProfileId firstProfileId;
    TxEvProfileId retryProfileId;
    TxEvProfileId orderedProfileId;
    TxEvProfileId controlProfileId;
} MrcSourceProfileConfig deriving(Bits, Eq, FShow);

typedef struct {
    TxEvProfileId       profileId;
    Bit#(3)             entryIndex;
    Bit#(8)             generation;
    MrcPathFeedbackKind kind;
    Bit#(16)            probeId;
} MrcPathFeedback deriving(Bits, Eq, FShow);

typedef struct {
    TxEvProfileId profileId;
    Bit#(3)       entryIndex;
    Bit#(8)       generation;
    Bit#(32)      entropy;
    Bit#(2)       channel;
    MrcPathId     pathId;
    Bit#(32)      outerDstIp;
    Bit#(2)       localPort;
    Bit#(1)       pathValid;
} MrcResolvedPath deriving(Bits, Eq, FShow);

typedef struct {
    TxEvProfileId profileId;
    Bit#(3)       entryIndex;
    Bit#(8)       generation;
    Bit#(32)      entropy;
    Bit#(2)       channel;
    Bit#(16)      probeId;
} MrcProbeRequest deriving(Bits, Eq, FShow);

typedef struct {
    TxTrafficClass trafficClass;
    TxEvProfileId  profileId;
} MrcNoPathEvent deriving(Bits, Eq, FShow);

typedef struct {
    TxRequestId   requestId;
    TxQpn         qpn;
    TxPsn         psn;
    TxPsnCount    packetIndex;
    Bit#(2)       channel;
    TxTrafficClass trafficClass;
    Bit#(1)       evValid;
    TxEvProfileId profileId;
    Bit#(3)       evIndex;
    Bit#(8)       evGeneration;
    Bit#(32)      entropy;
} TxEgressEvent deriving(Bits, Eq, FShow);

endpackage
