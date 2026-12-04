#include "forge/game/Game.hpp"
#include <iostream>

int main(int argc, char** argv) {
    if (argc != 4 || std::string(argv[2]) != "--out") {
        std::cerr << "Usage: forge_gamec FILE.forge --out PACKAGE.json\n";
        return 2;
    }
    try {
        forge::game::compilePackage(argv[1], argv[3]);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
