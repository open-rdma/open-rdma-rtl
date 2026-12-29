#include <z3++.h>
#include <iostream>

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    z3::context ctx;
    auto s = z3::tactic(ctx, "sat").mk_solver();
    s.from_file(argv[1]); // .dimacs suffix selects Z3's DIMACS parser
    std::cout << s.check() << '\n';
}
