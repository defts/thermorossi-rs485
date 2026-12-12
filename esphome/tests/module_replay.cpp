// Replays a session through the component's Module and prints what it says, one line per event,
// as tests/test_esphome_parity.py does with Python's Module. A session line:
//   <seconds> frame <hex>                   a frame heard: the module's answer in hex, or "-"
//   <seconds> send on|off                   "-"
//   <seconds> change power_level|fan_level <value>
//   <seconds> schedule on|off
//   <seconds> day <0-6> <6 registers>       the refusal, or "-"
#include <array>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include "modbus.h"
#include "module.h"

using namespace esphome::thermorossi_rs485;

namespace {

std::vector<uint8_t> hex_bytes(const std::string &digits) {
  if (digits.size() % 2)
    throw std::invalid_argument("odd number of hex digits");
  std::vector<uint8_t> bytes;
  for (size_t i = 0; i < digits.size(); i += 2)
    bytes.push_back(static_cast<uint8_t>(std::stoul(digits.substr(i, 2), nullptr, 16)));
  return bytes;
}

std::string hex(const std::vector<uint8_t> &bytes) {
  std::string out;
  char pair[3];
  for (uint8_t byte : bytes) {
    std::snprintf(pair, sizeof pair, "%02x", byte);
    out += pair;
  }
  return out;
}

std::string refusal_text(const char *reason) { return reason == nullptr ? "-" : reason; }

}  // namespace

int main(int argc, char **argv) {
  if (argc != 2) {
    std::cerr << "usage: module_replay SESSION\n";
    return 2;
  }
  std::ifstream session(argv[1]);
  Module module;
  FrameParser parser;
  std::string line;
  while (std::getline(session, line)) {
    std::istringstream words(line);
    double now;
    std::string what;
    if (!(words >> now >> what))
      continue;
    if (what == "frame") {
      std::string digits;
      words >> digits;
      const std::vector<uint8_t> bytes = hex_bytes(digits);
      for (const Frame &frame : parser.feed(bytes.data(), bytes.size())) {
        const auto answer = module.answer(frame, now);
        std::cout << (answer ? hex(*answer) : "-") << "\n";
      }
      parser.gap();
    } else if (what == "send") {
      std::string command;
      words >> command;
      module.send(command == "on" ? Command::ON : Command::OFF);
      std::cout << "-\n";
    } else if (what == "change") {
      std::string setting;
      int value;
      words >> setting >> value;
      const Setting &which = setting == "power_level" ? POWER_LEVEL : FAN_LEVEL;
      std::cout << refusal_text(module.change(which, static_cast<uint16_t>(value))) << "\n";
    } else if (what == "schedule") {
      std::string on;
      words >> on;
      std::cout << refusal_text(module.switch_schedule(on == "on")) << "\n";
    } else if (what == "day") {
      int day;
      std::array<uint16_t, 6> registers{};
      words >> day;
      for (uint16_t &value : registers)
        words >> value;
      std::cout << refusal_text(module.set_day(day, registers)) << "\n";
    }
  }
  return 0;
}
