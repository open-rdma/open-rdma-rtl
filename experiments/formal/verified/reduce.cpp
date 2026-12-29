// Davis-Putnam variable elimination before libz3's AST-based DIMACS importer.
// Keep small inputs untouched. For large CNFs, replace all clauses containing
// x or -x by all non-tautological resolvents. Abort the pivot if it grows the
// formula. This preserves SAT/UNSAT, not the assignment to eliminated wires.
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>
using Clause = std::vector<int>;

int main() {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);
    std::string line;
    while (std::getline(std::cin, line) && line[0] == 'c') {}
    int n, count;
    if (std::sscanf(line.c_str(), "p cnf %d %d", &n, &count) != 2) return 2;
    std::vector<Clause> cnf, uses(2*n+2);
    cnf.reserve(count);
    auto index = [](int lit) { return 2*std::abs(lit) + (lit < 0); };
    std::vector<int> free_ids;
    auto insert = [&](Clause c) {
        int i = cnf.size();
        if (!free_ids.empty()) { i = free_ids.back(); free_ids.pop_back(); }
        else cnf.emplace_back();
        for (int x : c) uses[index(x)].push_back(i);
        cnf[i] = std::move(c);
    };
    int lit;
    Clause c;
    while (std::cin >> lit) {
        if (lit > n || lit < -n) return 3;
        if (lit) c.push_back(lit);
        else {
            if (c.empty()) return 4;
            insert(std::move(c)); c.clear();
        }
    }
    if (!std::cin.eof() || count != int(cnf.size()) || !c.empty()) return 5;
    std::vector<Clause> added;
    auto resolve = [&](int pivot, Clause &pos, Clause &neg) {
        added.clear();
        if (pos.size()*neg.size() > 128) return false;
        for (int i : pos) for (int j : neg) {
            c.clear();
            bool tautology = false;
            for (int x : cnf[i]) if (x != pivot) c.push_back(x);
            for (int y : cnf[j]) if (y != -pivot) {
                if (std::find(c.begin(), c.end(), -y) != c.end()) { tautology = true; break; }
                if (std::find(c.begin(), c.end(), y) == c.end()) c.push_back(y);
            }
            if (tautology) continue;
            if (c.empty()) { std::cout << "p cnf 1 2\n1 0\n-1 0\n"; std::exit(0); }
            if (c.size() > 12 || added.size() >= pos.size() + neg.size()) return false;
            added.push_back(c);
        }
        return true;
    };
    int remaining = n;
    for (int pass=0; pass<16 && remaining>150000; ++pass) {
        remaining = 0;
        for (int k=1; k<=n; ++k) {
            int var = pass%2 ? k : n+1-k;
            auto &pos = uses[index(var)], &neg = uses[index(-var)];
            if (pos.empty() && neg.empty()) continue;
            if (!resolve(var, pos, neg)) { ++remaining; continue; }
            for (auto group : {&pos, &neg}) {
                for (int i : *group) {
                    for (int x : cnf[i]) if (std::abs(x) != var) {
                        auto &refs = uses[index(x)];
                        auto p = std::find(refs.begin(), refs.end(), i);
                        if (p == refs.end()) return 6;
                        *p = refs.back(); refs.pop_back();
                    }
                    cnf[i].clear(); free_ids.push_back(i);
                }
                group->clear();
            }
            for (auto &new_clause : added) insert(std::move(new_clause));
        }
        std::cerr << "remaining variables <= " << remaining << '\n';
    }
    int used = 0;
    std::vector<int> ids(n+1);
    for (auto &clause : cnf) for (int &x : clause) {
        int &id = ids[std::abs(x)];
        if (!id) id = ++used;
        x = x < 0 ? -id : id;
    }
    std::cout << "p cnf " << used << ' ' << cnf.size() - free_ids.size() << '\n';
    for (auto &clause : cnf) if (!clause.empty()) {
        for (int x : clause) std::cout << x << ' ';
        std::cout << "0\n";
    }
}
