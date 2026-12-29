// Experiment-local observer of the exact Vtop instance. No RTL is modified.
#include "Vtop.h"
#include "Vtop___024root.h"
#include "verilated.h"
#include "verilated_vpi.cpp"
#include <cstdlib>
#include <cstdio>
#include <fstream>
#include <string>

namespace {
Vtop* model = nullptr;
std::ofstream m6, lifecycle;
bool last_clk = false;
unsigned long long last_post_ps = ~0ULL, samples = 0, limit = 20000, seq = 0;

void open_streams() {
    if (m6.is_open()) return;
    const char* a = std::getenv("E2_M6_TRACE_PATH");
    const char* b = std::getenv("E2_REPLAY_TRACE_PATH");
    if (!a || !b) std::abort();
    m6.open(a); lifecycle.open(b);
    if (!m6 || !lifecycle) std::abort();
    const char* cap = std::getenv("E2_M6_TRACE_MAX_CHANGES");
    if (cap) limit = std::strtoull(cap, nullptr, 10);
}
template <size_t N> std::string hexwide(const VlWide<N>& value) {
    std::string text;
    for (int i = N - 1; i >= 0; --i) {
        char word[9]; std::snprintf(word, sizeof(word), "%08x", value[i]);
        text += word;
    }
    return text;
}
void event(const char* name, unsigned long long cycle, unsigned handle,
           unsigned long long allocated, const std::string& extra = "") {
    lifecycle << "{\"seq\":" << seq++ << ",\"cycle\":" << cycle
              << ",\"event\":\"" << name << "\",\"handle\":" << handle
              << ",\"allocated_before\":" << allocated << extra << "}\n";
}
}

// Called before eval_step. Internal FIFO controls/data are the settled values
// from the preceding low half-cycle. Capture each rising edge exactly once,
// before sequential FIFO dequeue changes its first word.
extern "C" void e2_trace_pre_eval() {
    if (!model) return;
    open_streams();
    bool clk = model->CLK;
    bool rising = clk && !last_clk;
    last_clk = clk;
    if (!rising || !model->RST_N || samples >= limit) return;
    const auto& r = *model->rootp;
    unsigned long long cycle = static_cast<unsigned long long>(sc_time_stamp()) / 2000;
    auto allocated = r.mkTestE2e__DOT__dut__DOT__replay_allocated;
#define R(name) r.mkTestE2e__DOT__dut__DOT__replay_##name
    if (R(allocateQ__024ENQ) && R(allocateQ__024FULL_N)) {
        auto raw = R(allocateQ__024D_IN);
        event("replay_allocate_accept", cycle, unsigned(raw >> 13), allocated,
              ",\"length\":" + std::to_string(raw & 8191ULL));
    }
    if (R(retireQ__024ENQ) && R(retireQ__024FULL_N))
        event("replay_retire_accept", cycle, R(retireQ__024D_IN), allocated);
    if (R(retireQ__024DEQ) && R(retireQ__024EMPTY_N)
        && R(retiredQ__024ENQ) && R(retiredQ__024FULL_N))
        event("replay_store_retire", cycle, R(retireQ__024D_OUT), allocated,
              ",\"ack_handle\":" + std::to_string(R(retiredQ__024D_IN)));
#undef R
    if (r.mkTestE2e__DOT__dut__DOT__retx__DOT__state__DOT__retiredQ__024DEQ
        && r.mkTestE2e__DOT__dut__DOT__retx__DOT__state__DOT__retiredQ__024EMPTY_N)
        event("m9_retired_ack_consume", cycle,
              r.mkTestE2e__DOT__dut__DOT__retx__DOT__state__DOT__retiredQ__024D_OUT, allocated);
    if (r.mkTestE2e__DOT__dut__DOT__tap_sentQ__024DEQ
        && r.mkTestE2e__DOT__dut__DOT__tap_sentQ__024EMPTY_N) {
        const auto& v = r.mkTestE2e__DOT__dut__DOT__tap_sentQ__024D_OUT;
        event("m9_sent_accept", cycle, v[1], allocated,
              ",\"sent_raw_hex\":\"" + hexwide(v) + "\"");
    }
    lifecycle.flush();
}

// Once per evaluated rising edge, after sequential commit. Time is ps/2000,
// i.e. the same 2 ns model cycles used by the Python raw-event sink.
extern "C" void e2_m6_trace_sample() {
    if (!model) return;
    open_streams();
    unsigned long long ps = static_cast<unsigned long long>(sc_time_stamp());
    if (!model->CLK || ps == last_post_ps || samples >= limit) return;
    last_post_ps = ps;
    ++samples;
    const auto& r = *model->rootp;
    m6 << "{\"cycle\":" << ps / 2000 << ",\"CLK\":" << unsigned(model->CLK)
       << ",\"RST_N\":" << unsigned(model->RST_N);
#define F(name) m6 << ",\"window_" #name "\":" << unsigned(r.mkTestE2e__DOT__dut__DOT__rx__DOT__window_##name)
    F(phase); F(qpReg); F(pendingScanQp); F(pendingScanIndex); F(scanAgeReg);
    F(scanValidReg); F(scanDisposition); F(nextPsnReg); F(establishingReg);
    F(pendingValid_0); F(pendingValid_1); F(pendingValid_2); F(pendingValid_3);
#undef F
#define W(name) m6 << ",\"window_" #name "\":\"" << hexwide(r.mkTestE2e__DOT__dut__DOT__rx__DOT__window_##name) << "\""
    W(packetReg); W(scanPacketReg); W(stateReg); W(states_0); W(states_1); W(states_2); W(states_3);
#undef W
    m6 << ",\"replay_allocated_after\":" << r.mkTestE2e__DOT__dut__DOT__replay_allocated << "}\n";
    m6.flush();
}
extern "C" void e2_m6_trace_set_model(void* value) { model = static_cast<Vtop*>(value); }
