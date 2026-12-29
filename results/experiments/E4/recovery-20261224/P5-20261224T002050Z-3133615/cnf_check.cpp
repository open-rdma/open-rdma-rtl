// Independent DIMACS CNF checker using the system Z3 library (not Yosys SAT).
// Reads a CNF file, solves it, optionally emits the complete satisfying
// assignment. This tool does not import any Yosys Python or netlist code.
#include <z3++.h>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>
#include <map>
int main(int argc, char** argv) {
    if (argc < 2) { std::cerr << "usage: cnf_check FILE.cnf [--model model.txt]\n"; return 2; }
    std::ifstream in(argv[1]);
    if (!in) { std::cerr << "cannot open " << argv[1] << "\n"; return 2; }
    z3::context ctx;
    z3::solver solver(ctx);
    std::map<int, z3::expr> vars;
    std::string line;
    int declared = 0, clauses = 0;
    auto getvar = [&](int lit) -> z3::expr {
        int n = std::abs(lit);
        auto it = vars.find(n);
        if (it == vars.end()) {
            std::ostringstream name; name << "v" << n;
            z3::expr v = ctx.bool_const(name.str().c_str());
            it = vars.emplace(n, v).first;
        }
        return it->second;
    };
    while (std::getline(in, line)) {
        if (line.empty() || line[0] == 'c') continue;
        if (line[0] == 'p') {
            std::istringstream ss(line); std::string p, kind; ss >> p >> kind >> declared >> clauses;
            if (p != "p" || kind != "cnf") return 2;
            continue;
        }
        std::istringstream ss(line);
        std::vector<z3::expr> lits;
        int lit;
        while (ss >> lit && lit != 0) {
            z3::expr v = getvar(lit);
            lits.push_back(lit > 0 ? v : !v);
        }
        z3::expr_vector vec(ctx);
        for (auto& e : lits) vec.push_back(e);
        solver.add(z3::mk_or(vec));
    }
    z3::check_result result = solver.check();
    if (result == z3::sat) {
        std::cout << "SAT\n";
        if (argc >= 4 && std::string(argv[2]) == "--model") {
            z3::model model = solver.get_model();
            std::ofstream out(argv[3]);
            for (int i = 1; i <= declared; ++i) {
                auto it = vars.find(i);
                bool value = false;
                if (it != vars.end()) value = model.eval(it->second, true).is_true();
                out << i << " " << (value ? 1 : 0) << "\n";
            }
        }
        return 10;
    }
    if (result == z3::unsat) { std::cout << "UNSAT\n"; return 20; }
    std::cout << "UNKNOWN\n"; return 30;
}
