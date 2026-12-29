// Two-level 8x8 logical-path network replay. Network-only; no RTL RX or controller.
#include "common/four-path-roce.h"
#include "ns3/core-module.h"
#include "ns3/internet-module.h"
#include "ns3/ipv4-queue-disc-item.h"
#include "ns3/point-to-point-module.h"
#include "ns3/traffic-control-module.h"
#include <fstream>
#include <set>
#include <unordered_map>

using namespace ns3;
using ns3lab::Require;

namespace {
constexpr uint32_t kPaths = 64;
constexpr uint32_t kLinks = 81; // access + 8 level-0 + 64 level-1 + 8 level-2
constexpr uint32_t kLevel0Base = 1;
constexpr uint32_t kLevel1Base = 9;
constexpr uint32_t kLevel2Base = 73;

struct Input {
    uint64_t id, time;
    uint32_t channel, expectedPath;
    std::vector<uint8_t> frame;
};

uint64_t Fnv1a(const std::vector<uint8_t>& bytes, size_t begin, size_t end) {
    uint64_t hash = 14695981039346656037ULL;
    for (size_t i = begin; i < end; ++i) {
        hash ^= bytes[i];
        hash *= 1099511628211ULL;
    }
    return hash;
}

struct LinkStats {
    uint64_t enqueued = 0, dequeued = 0, dropped = 0, marked = 0, peak = 0;
};

struct Run {
    std::ofstream events;
    std::map<uint64_t, Input> packets;
    std::map<uint32_t, uint32_t> routes;
    std::set<uint64_t> received, dropped;
    std::array<LinkStats, kLinks> links{};
    std::array<uint64_t, kPaths> traversals{};
    std::array<uint64_t, kPaths> pathCounts{};
    std::map<uint64_t, uint32_t> packetHops;
    uint64_t sent = 0, ce = 0, faultDrops = 0;
    int64_t lossPacket = -1, lossBurstStart = -1;
    uint32_t lossBurstCount = 0;
    uint64_t pathSkewNs = 0;
    std::unordered_map<uint64_t, std::string> injectedFaults;
    bool ect = false;
    Ptr<Socket> sender;

    void Event(const std::string& kind, uint64_t id, int link = -1,
               const std::string& detail = "-", int ttl = -1, int ecn = -1, uint32_t dst = 0) {
        events << kind << '\t' << id << '\t' << Simulator::Now().GetPicoSeconds()
               << '\t' << link << '\t' << detail << '\t' << ttl << '\t' << ecn << '\t' << dst << '\n';
    }
    uint64_t Id(Ptr<const Packet> packet) {
        ns3lab::FrameIdTag tag;
        Require(packet->PeekPacketTag(tag), "missing experiment packet ID");
        return tag.Get();
    }
    void QueueEvent(const char* kind, uint32_t link, Ptr<const QueueDiscItem> item) {
        auto id = Id(item->GetPacket());
        Require(packets.count(id) == 1, "queue event for unknown packet");
        auto& stats = links.at(link);
        if (std::string(kind) == "enqueue") ++stats.enqueued;
        if (std::string(kind) == "dequeue") {
            ++stats.dequeued;
        }
        if (std::string(kind) == "mark") ++stats.marked;
        if (std::string(kind) == "drop") ++stats.dropped;
        Event(std::string("q_") + kind, Id(item->GetPacket()), link);
    }
    void Drop(uint32_t link, Ptr<const QueueDiscItem> item) {
        auto id = Id(item->GetPacket());
        Require(packets.count(id) == 1, "drop of unknown packet");
        Require(dropped.insert(id).second, "packet dropped twice");
        ++links.at(link).dropped;
        Event("drop", id, link);
    }
    void Occupancy(uint32_t link, uint32_t value) {
        links.at(link).peak = std::max(links.at(link).peak, uint64_t(value));
        Event("occupancy", 0, link, std::to_string(value));
    }
    void Hop(uint32_t link, Ptr<const Packet> packet) {
        if (link == 0) return;
        auto id = Id(packet);
        Require(packets.count(id) == 1, "forwarded unknown packet");
        std::vector<uint8_t> raw(packet->GetSize());
        packet->CopyData(raw.data(), raw.size());
        Require(raw.size() >= 22 && raw[0] == 0x00 && (raw[1] == 0x21 || raw[1] == 0x57),
                "expected PPP IPv4 frame at egress");
        uint32_t dst = uint32_t(raw[18]) << 24 | uint32_t(raw[19]) << 16 |
                       uint32_t(raw[20]) << 8 | uint32_t(raw[21]);
        auto routed = routes.find(dst);
        Require(routed != routes.end(), "forwarded packet has unknown destination alias");
        auto path = routed->second;
        Require(packets.at(id).expectedPath == path, "actual outer destination alias differs from expected path");
        auto expected = ExpectedLink(path, packetHops[id]);
        Require(link == expected, "actual link differs from independent expected route");
        ++packetHops[id];
        ++traversals[path];
        Event("hop", id, link);
    }
    static uint32_t ExpectedLink(uint32_t path, uint32_t hop) {
        auto i = path / 8, j = path % 8;
        Require(path < kPaths && hop < 3, "too many forwarding hops");
        if (hop == 0) return kLevel0Base + i;
        if (hop == 1) return kLevel1Base + 8 * i + j;
        return kLevel2Base + j;
    }
    static std::string LinkName(uint32_t link) {
        if (link == 0) return "source->leaf (SHARED)";
        if (link < kLevel1Base) return "leaf->A[" + std::to_string(link - kLevel0Base) + "]";
        if (link < kLevel2Base) return "A[" + std::to_string((link - kLevel1Base) / 8) + "]->B[" +
                                    std::to_string((link - kLevel1Base) % 8) + "]";
        return "B[" + std::to_string(link - kLevel2Base) + "]->receiver (SHARED across i)";
    }
    const Input& Packet(uint64_t id) {
        auto found = packets.find(id);
        Require(found != packets.end(), "event references unknown packet ID");
        return found->second;
    }
    void Send(Input in) {
        Require(packets.emplace(in.id, in).second, "duplicate input packet ID");
        auto bytes = in.frame;
        Require(bytes.size() >= 42 && bytes[14] == 0x45 && bytes[23] == 17,
                "expected actual Ethernet/IPv4/UDP RTL frame");
        Require(ns3lab::Read16(bytes, 16) == bytes.size() - 14, "IP length/frame length mismatch");
        Require(ns3lab::Ipv4Checksum(bytes, 14) == 0, "bad source IPv4 checksum");
        if (ect) {
            Require((bytes[15] & 3) != 3, "congestion-experiment packets must be ECN-Capable");
            bytes[15] = (bytes[15] & 0xfc) | 2;
            bytes[24] = bytes[25] = 0;
            auto sum = ns3lab::Ipv4Checksum(bytes, 14);
            bytes[24] = sum >> 8;
            bytes[25] = sum & 255;
        }
        auto ipLength = ns3lab::Read16(bytes, 16);
        auto payloadHash = Fnv1a(bytes, 34, 14 + ipLength);
        auto destination = Ipv4Address(ns3lab::Read32(bytes, 30));
        auto packet = Create<ns3::Packet>(bytes.data() + 14, ipLength);
        packet->AddPacketTag(ns3lab::FrameIdTag(in.id));
        ++sent;
        ++pathCounts[in.expectedPath];
        Event("send", in.id, -1, std::to_string(payloadHash), bytes[22], bytes[15] & 3,
              ns3lab::Read32(bytes, 30));
        auto fault = injectedFaults.find(in.id);
        if (fault != injectedFaults.end()) {
            ++faultDrops;
            Event("fault_drop", in.id, 0, fault->second, bytes[22], bytes[15] & 3,
                  ns3lab::Read32(bytes, 30));
            return;
        }
        Require(sender->SendTo(packet, 0, InetSocketAddress(destination, 17)) >= 0,
                "raw IP send rejected");
    }
    void Receive(Ptr<Socket> socket) {
        // Raw-socket delivery is checked independently by the runner from event data.
        while (auto packet = socket->Recv()) {
            auto id = Id(packet);
            Require(packets.count(id) == 1, "delivery of unknown packet");
            Require(received.insert(id).second, "duplicate delivery");
            Ipv4Header ip;
            packet->RemoveHeader(ip);
            const auto& original = packets.at(id).frame;
            auto ipLength = ns3lab::Read16(original, 16);
            Require(packet->GetSize() == uint32_t(ipLength - 20), "changed IPv4 payload length");
            std::vector<uint8_t> bytes(packet->GetSize());
            packet->CopyData(bytes.data(), bytes.size());
            Require(std::equal(bytes.begin(), bytes.end(), original.begin() + 34), "changed UDP/MRC/payload bytes");
            Require(Fnv1a(original, 34, 14 + ipLength) == Fnv1a(bytes, 0, bytes.size()), "changed payload digest");
            Require(ip.GetDestination().Get() == ns3lab::Read32(original, 30), "destination changed in fabric");
            Require(packetHops.at(id) == 3, "delivery without exactly three forwarding hops");
            Require(ip.GetTtl() + 3 == original[22], "TTL delta must be 3 (leaf, A, B forwarding hops)");
            if (ect) Require(ip.GetEcn() != 0, "synthetic ECT receiver got non-ECT packet");
            if (ip.GetEcn() == Ipv4Header::ECN_CE) ++ce;
            Event("receive", id, -1, std::to_string(Fnv1a(bytes, 0, bytes.size())), ip.GetTtl(), ip.GetEcn(), ip.GetDestination().Get());
        }
    }

};
void QueueEventTrace(Run* run, uint32_t link, const char* kind, Ptr<const QueueDiscItem> item) { run->QueueEvent(kind, link, item); }
void MarkTrace(Run* run, uint32_t link, Ptr<const QueueDiscItem> item, const char*) { run->QueueEvent("mark", link, item); }
void DropTrace(Run* run, uint32_t link, Ptr<const QueueDiscItem> item) { run->Drop(link, item); }
void OccupancyTrace(Run* run, uint32_t link, uint32_t value, uint32_t) { run->Occupancy(link, value); }
void HopTrace(Run* run, uint32_t link, Ptr<const Packet> packet) { run->Hop(link, packet); }
} // namespace

int main(int argc, char** argv) {
    try {
        std::string input, routesFile, output, mode = "uncongested", bottleneck = "1Gbps";
        uint32_t copies = 1, seed = 1, runNumber = 1, lossBurstCount = 0;
        uint64_t periodPs = 2000000, pathSkewNs = 0;
        int64_t lossPacket = -1, lossBurstStart = -1;
        bool ect = false;
        CommandLine cmd;
        cmd.AddValue("input", "TSV: id time_ps channel expected_path frame_hex", input);
        cmd.AddValue("routes", "Independent TSV: destination_ipv4_uint path_index", routesFile);
        cmd.AddValue("output", "Output artifact prefix", output);
        cmd.AddValue("copies", "Explicit trace repetition, not additional RTL executions", copies);
        cmd.AddValue("periodPs", "Repeat interval in ps", periodPs);
        cmd.AddValue("bottleneck", "Level-0 and level-1 link rate", bottleneck);
        cmd.AddValue("syntheticEct", "NETWORK-ONLY ECT positive control", ect);
        cmd.AddValue("mode", "uncongested or congested", mode);
        cmd.AddValue("seed", "ns-3 random seed", seed);
        cmd.AddValue("run", "ns-3 random run", runNumber);
        cmd.AddValue("lossPacket", "Inject one deterministic source drop for repeated packet ID", lossPacket);
        cmd.AddValue("lossBurstStart", "Inject deterministic contiguous source drops starting at ID", lossBurstStart);
        cmd.AddValue("lossBurstCount", "Number of contiguous source drops (requires lossBurstStart)", lossBurstCount);
        cmd.AddValue("pathSkewNs", "Add (pathId % 8) * this many nanoseconds to scheduled send time", pathSkewNs);
        cmd.Parse(argc, argv);
        Require(!input.empty() && !routesFile.empty() && !output.empty() && copies > 0,
                "input/routes/output and positive copies required");
        Require(mode == "uncongested" || mode == "congested", "unknown mode");
        Require(!ect || mode == "congested", "synthetic ECT is allowed only in congested positive control");
        Require(mode != "congested" || bottleneck != "100Gbps", "congested mode needs a bottleneck rate");
        Time::SetResolution(Time::PS);
        RngSeedManager::SetSeed(seed);
        RngSeedManager::SetRun(runNumber);
        GlobalValue::Bind("ChecksumEnabled", BooleanValue(true));
        Run experiment;
        experiment.ect = ect;
        experiment.lossPacket = lossPacket;
        experiment.lossBurstStart = lossBurstStart;
        experiment.lossBurstCount = lossBurstCount;
        experiment.pathSkewNs = pathSkewNs;
        if (lossPacket >= 0) experiment.injectedFaults[uint64_t(lossPacket)] = "single_packet";
        for (uint32_t index = 0; index < lossBurstCount; ++index) {
            experiment.injectedFaults[uint64_t(lossBurstStart) + index] = "burst";
        }
        experiment.events.open(output + "-events.tsv");
        Require(bool(experiment.events), "cannot open event output");
        experiment.events << "kind\tid\ttime_ps\tlink\tdetail\tttl\tecn\tdst\n";
        std::ifstream routeStream(routesFile);
        std::string routeHeader;
        std::getline(routeStream, routeHeader);
        if (routeHeader.find("destination_ipv4_uint") != 0) {
            routeStream.clear();
            routeStream.seekg(0);
        }
        uint32_t destination, path;
        while (routeStream >> destination >> path) {
            Require(path < kPaths && experiment.routes.emplace(destination, path).second,
                    "invalid/duplicate route");
        }
        Require(routeStream.eof() && experiment.routes.size() == kPaths,
                "route file must contain exactly 64 unique aliases");
        std::set<uint32_t> routePaths;
        for (const auto& [dst, index] : experiment.routes) routePaths.insert(index);
        Require(routePaths.size() == kPaths, "route aliases must cover path indices 0..63 exactly once");
        std::ifstream frameStream(input);
        std::string frameHeader;
        std::getline(frameStream, frameHeader);
        if (frameHeader.find("id") != 0) {
            frameStream.clear();
            frameStream.seekg(0);
        }
        std::vector<Input> frames;
        Input in;
        std::string hex;
        while (frameStream >> in.id >> in.time >> in.channel >> in.expectedPath >> hex) {
            in.frame = ns3lab::DecodeHex(hex);
            Require(in.frame.size() >= 42 && in.expectedPath < kPaths, "invalid frame/path");
            Require(experiment.routes.at(ns3lab::Read32(in.frame, 30)) == in.expectedPath,
                    "RTL outer destination contradicts independently configured path");
            frames.push_back(in);
        }
        Require(frameStream.eof() && !frames.empty(), "invalid/empty frame file");
        Require(lossPacket < int64_t(frames.size() * copies), "single loss ID outside repeated trace");
        Require(lossBurstStart < 0 || uint64_t(lossBurstStart) + lossBurstCount <= frames.size() * copies,
                "burst loss range outside repeated trace");
        Require((lossBurstStart < 0) == (lossBurstCount == 0), "burst start/count must be specified together");
        Require((lossBurstStart < 0) || (lossPacket < 0), "single loss and burst loss are mutually exclusive");
        std::set<uint32_t> exercised;
        for (const auto& frame : frames) exercised.insert(frame.expectedPath);
        Require(exercised.size() == kPaths, "all 64 paths must be exercised by input frames");

        NodeContainer nodes;
        nodes.Create(19); // source, leaf, A[0..7], B[0..7], receiver
        InternetStackHelper internet;
        internet.Install(nodes);
        Ipv4StaticRoutingHelper routing;
        PointToPointHelper fast;
        fast.SetDeviceAttribute("DataRate", StringValue("100Gbps"));
        fast.SetDeviceAttribute("Mtu", UintegerValue(9000));
        fast.SetChannelAttribute("Delay", StringValue("200ns"));
        fast.SetQueue("ns3::DropTailQueue<Packet>", "MaxSize", StringValue("100000p"));
        auto access = fast.Install(nodes.Get(0), nodes.Get(1));
        Ipv4AddressHelper addresses;
        std::array<NetDeviceContainer, 8> level0, level2;
        std::array<std::array<NetDeviceContainer, 8>, 8> level1;
        std::array<Ipv4InterfaceContainer, 8> ip0, ip2;
        std::array<std::array<Ipv4InterfaceContainer, 8>, 8> ip1;
struct InstalledLink {
    NetDeviceContainer devices;
    Ipv4InterfaceContainer interfaces;
};
auto installLink = [&](uint32_t link, NodeContainer pair, const std::string& subnet,
                       const std::string& rate, const std::string& delay) {
    PointToPointHelper helper;
    helper.SetDeviceAttribute("DataRate", StringValue(rate));
    helper.SetDeviceAttribute("Mtu", UintegerValue(9000));
    helper.SetChannelAttribute("Delay", StringValue(delay));
    helper.SetQueue("ns3::DropTailQueue<Packet>", "MaxSize", StringValue("1p"));
    auto devices = helper.Install(pair);
    addresses.SetBase(subnet.c_str(), "255.255.255.252");
    auto interfaces = addresses.Assign(devices);
    TrafficControlHelper traffic;
    NetDeviceContainer egress;
    egress.Add(devices.Get(0));
    traffic.Uninstall(egress);
    bool congestible = link != 0;
    traffic.SetRootQueueDisc("ns3::RedQueueDisc", "UseEcn", BooleanValue(true),
        "UseHardDrop", BooleanValue(false), "QW", DoubleValue(1.0),
        "MinTh", DoubleValue(congestible ? 1 : 4),
        "MaxTh", DoubleValue(congestible ? 2 : 8),
        "MaxSize", QueueSizeValue(QueueSize(congestible ? "8p" : "64p")),
        "LinkBandwidth", DataRateValue(DataRate(rate)),
        "LinkDelay", TimeValue(Time(delay)));
    auto queue = traffic.Install(egress).Get(0);
    queue->TraceConnectWithoutContext("Enqueue", MakeBoundCallback(&QueueEventTrace, &experiment, link, "enqueue"));
    queue->TraceConnectWithoutContext("Dequeue", MakeBoundCallback(&QueueEventTrace, &experiment, link, "dequeue"));
    queue->TraceConnectWithoutContext("Mark", MakeBoundCallback(&MarkTrace, &experiment, link));
    queue->TraceConnectWithoutContext("Drop", MakeBoundCallback(&DropTrace, &experiment, link));
    queue->TraceConnectWithoutContext("PacketsInQueue", MakeBoundCallback(&OccupancyTrace, &experiment, link));
    devices.Get(0)->TraceConnectWithoutContext("PhyTxBegin", MakeBoundCallback(&HopTrace, &experiment, link));
    return InstalledLink{devices, interfaces};
};
auto accessLink = installLink(0, NodeContainer(nodes.Get(0), nodes.Get(1)), "10.1.0.0", "100Gbps", "200ns");
auto accessIp = accessLink.interfaces;
auto sourceIp = nodes.Get(0)->GetObject<Ipv4>();
std::set<uint32_t> sources;
for (const auto& frame : frames) sources.insert(ns3lab::Read32(frame.frame, 26));
for (auto source : sources) {
    sourceIp->AddAddress(1, Ipv4InterfaceAddress(Ipv4Address(source), Ipv4Mask("255.255.255.255")));
}
routing.GetStaticRouting(sourceIp)->SetDefaultRoute(accessIp.GetAddress(1), 1);
for (uint32_t i = 0; i < 8; ++i) {
    auto link = installLink(kLevel0Base + i, NodeContainer(nodes.Get(1), nodes.Get(2 + i)),
                            "10.2." + std::to_string(i) + ".0", bottleneck,
                            std::to_string(200 + 100 * i) + "ns");
    level0[i] = link.devices;
    ip0[i] = link.interfaces;
    auto exit = installLink(kLevel2Base + i, NodeContainer(nodes.Get(10 + i), nodes.Get(18)),
                            "10.4." + std::to_string(i) + ".0", "100Gbps",
                            std::to_string(200 + 50 * i) + "ns");
    level2[i] = exit.devices;
    ip2[i] = exit.interfaces;
    for (uint32_t j = 0; j < 8; ++j) {
        auto middle = installLink(kLevel1Base + 8 * i + j,
                                  NodeContainer(nodes.Get(2 + i), nodes.Get(10 + j)),
                                  "10.3." + std::to_string(i * 8 + j) + ".0", bottleneck,
                                  std::to_string(200 + 25 * j) + "ns");
        level1[i][j] = middle.devices;
        ip1[i][j] = middle.interfaces;
    }
}
auto leafIp = nodes.Get(1)->GetObject<Ipv4>();
auto sinkIp = nodes.Get(18)->GetObject<Ipv4>();
for (uint32_t i = 0; i < 8; ++i) {
    auto leafIf = leafIp->GetInterfaceForDevice(level0[i].Get(0));
    auto sinkIf = sinkIp->GetInterfaceForDevice(level2[i].Get(1));
    for (uint32_t j = 0; j < 8; ++j) {
        auto path = 8 * i + j;
        auto alias = Ipv4Address(experiment.routes.begin()->first);
        for (const auto& [dst, index] : experiment.routes) {
            if (index == path) alias = Ipv4Address(dst);
        }
        auto aIp = nodes.Get(2 + i)->GetObject<Ipv4>();
        auto bIp = nodes.Get(10 + j)->GetObject<Ipv4>();
        auto aIf = aIp->GetInterfaceForDevice(level1[i][j].Get(0));
        auto bIf = bIp->GetInterfaceForDevice(level2[j].Get(0));
        sinkIp->AddAddress(sinkIf, Ipv4InterfaceAddress(alias, Ipv4Mask("255.255.255.255")));
        routing.GetStaticRouting(leafIp)->AddHostRouteTo(alias, ip0[i].GetAddress(1), leafIf);
        routing.GetStaticRouting(aIp)->AddHostRouteTo(alias, ip1[i][j].GetAddress(1), aIf);
        routing.GetStaticRouting(bIp)->AddHostRouteTo(alias, ip2[j].GetAddress(1), bIf);
    }
}
experiment.sender = Socket::CreateSocket(nodes.Get(0), Ipv4RawSocketFactory::GetTypeId());
experiment.sender->SetAttribute("Protocol", UintegerValue(17));
experiment.sender->SetAttribute("IpHeaderInclude", BooleanValue(true));
auto receiver = Socket::CreateSocket(nodes.Get(18), Ipv4RawSocketFactory::GetTypeId());
receiver->SetAttribute("Protocol", UintegerValue(17));
receiver->SetRecvCallback(MakeCallback(&Run::Receive, &experiment));
auto start = std::min_element(frames.begin(), frames.end(), [](const auto& a, const auto& b) { return a.time < b.time; })->time;
uint64_t serial = 0;
for (uint32_t copy = 0; copy < copies; ++copy) {
    for (auto frame : frames) {
        frame.id = serial++;
        frame.time = 1000000 + frame.time - start + copy * periodPs +
                     (frame.expectedPath % 8) * pathSkewNs * 1000;
        Simulator::Schedule(PicoSeconds(frame.time), &Run::Send, &experiment, frame);
    }
}
Simulator::Run();
Require(experiment.sent == experiment.packets.size(), "unsent experiment packets");
Require(experiment.received.size() + experiment.dropped.size() + experiment.faultDrops == experiment.sent,
        "packet conservation failure: in-flight/unobserved drop/fault");
for (auto id : experiment.received) Require(!experiment.dropped.count(id), "packet both dropped and delivered");
std::ofstream report(output + ".json");
Require(bool(report), "cannot write summary");
report << "{\n  \"status\": \"PASS\",\n  \"scope\": \"network_only_two_level_64_logical_path_IPv4_routing\",\n"
       << "  \"rtl_receiver\": false,\n  \"rtl_congestion_feedback_connected\": false,\n"
       << "  \"fault_model\": \"experiment_local_deterministic_source_injection\",\n"
       << "  \"injected_fault_drops\": " << experiment.faultDrops << ",\n"
       << "  \"loss_packet\": " << experiment.lossPacket << ",\n"
       << "  \"loss_burst_start\": " << experiment.lossBurstStart << ",\n"
       << "  \"loss_burst_count\": " << experiment.lossBurstCount << ",\n"
       << "  \"path_skew_ns\": " << experiment.pathSkewNs << ",\n"
       << "  \"synthetic_ect\": " << (ect ? "true" : "false") << ",\n"
       << "  \"mode\": \"" << mode << "\",\n  \"trace_copies\": " << copies << ",\n"
       << "  \"seed\": " << seed << ",\n  \"run\": " << runNumber << ",\n"
       << "  \"sent\": " << experiment.sent << ",\n  \"received\": " << experiment.received.size()
       << ",\n  \"dropped\": " << experiment.dropped.size()
       << ",\n  \"fault_drops\": " << experiment.faultDrops
       << ",\n  \"mark_events\": " << [&] { uint64_t n = 0; for (const auto& l : experiment.links) n += l.marked; return n; }()
       << ",\n  \"received_ce\": " << experiment.ce << ",\n";
report << "  \"links\": [\n";
for (uint32_t link = 0; link < kLinks; ++link) {
    const auto& stats = experiment.links[link];
    uint32_t level = link == 0 ? 0 : (link < kLevel1Base ? 1 : (link < kLevel2Base ? 2 : 3));
    uint32_t i = link >= kLevel0Base && link < kLevel1Base ? link - kLevel0Base :
                 (link >= kLevel1Base && link < kLevel2Base ? (link - kLevel1Base) / 8 : 0);
    uint32_t j = link >= kLevel1Base && link < kLevel2Base ? (link - kLevel1Base) % 8 :
                 (link >= kLevel2Base ? link - kLevel2Base : 0);
    report << "    {\"index\": " << link << ", \"level\": " << level << ", \"i\": " << i << ", \"j\": " << j
           << ", \"name\": \"" << Run::LinkName(link) << "\""
           << ", \"enqueued\": " << stats.enqueued << ", \"dequeued\": " << stats.dequeued
           << ", \"dropped\": " << stats.dropped << ", \"marked\": " << stats.marked
           << ", \"peak_queue_packets\": " << stats.peak << "}" << (link + 1 == kLinks ? "\n" : ",\n");
}
report << "  ],\n  \"routed_packets\": [";
for (uint32_t path = 0; path < kPaths; ++path) report << experiment.pathCounts[path] << (path + 1 == kPaths ? "" : ",");
report << "]\n}\n";
Simulator::Destroy();
return 0;
    } catch (const std::exception& error) {
        std::cerr << "routed64 experiment failed: " << error.what() << '\n';
        return 1;
    }
}
