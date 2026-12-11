// Replays a capture (format in src/thermorossi_rs485/capture.py) and prints the stove's state after
// each frame, then once more after the link has dropped: one JSON object a line, with the keys and
// values of Python's StoveState.as_dict(). The local time is fixed, in minutes since Monday 00:00.
#include <cstdio>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

#include "modbus.h"
#include "stove.h"

using namespace esphome::thermorossi_rs485;

namespace {

const char *const DAYS[] = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"};

std::vector<uint8_t> hex_bytes(const std::string &text) {
  std::string digits;
  for (char c : text) {
    if (c != ' ')
      digits += c;
  }
  if (digits.size() % 2)
    throw std::invalid_argument("odd number of hex digits");
  std::vector<uint8_t> bytes;
  for (size_t i = 0; i < digits.size(); i += 2) {
    size_t used = 0;
    const std::string pair = digits.substr(i, 2);
    bytes.push_back(static_cast<uint8_t>(std::stoul(pair, &used, 16)));
    if (used != 2)
      throw std::invalid_argument("not hex");
  }
  return bytes;
}

std::string quoted(const std::string &text) { return "\"" + text + "\""; }

std::string on_off(const std::optional<bool> &value) {
  if (!value)
    return "null";
  return quoted(*value ? "ON" : "OFF");
}

std::string text(const std::optional<std::string> &value) { return value ? quoted(*value) : "null"; }

template<typename T> std::string integer(const std::optional<T> &value) {
  return value ? std::to_string(*value) : "null";
}

// Enough digits to read back the same double.
std::string number(double value) {
  char out[32];
  std::snprintf(out, sizeof out, "%.17g", value);
  std::string result = out;
  if (result.find_first_of(".e") == std::string::npos)
    result += ".0";
  return result;
}

std::string week(const std::optional<Week> &value) {
  if (!value)
    return "null";
  std::string out = "{";
  for (size_t day = 0; day < value->size(); day++) {
    out += (day ? ", " : "") + quoted(DAYS[day]) + ": [";
    for (size_t i = 0; i < (*value)[day].size(); i++) {
      const Slot &slot = (*value)[day][i];
      out += (i ? ", [" : "[") + quoted(time_text(slot.on)) + ", " + quoted(time_text(slot.off)) + "]";
    }
    out += "]";
  }
  return out + "}";
}

std::string json(const StoveState &s) {
  std::string alarms = "[";
  for (size_t i = 0; i < s.alarms.size(); i++)
    alarms += (i ? ", " : "") + quoted(s.alarms[i]);
  alarms += "]";
  const std::vector<std::pair<const char *, std::string>> fields = {
      {"stove", on_off(s.stove)},
      {"status", text(s.status)},
      {"status_code", integer(s.status_code)},
      {"phase", text(s.phase)},
      {"phase_code", integer(s.phase_code)},
      {"flue_gas_temperature", integer(s.flue_gas_temperature)},
      {"power_level", integer(s.power_level)},
      {"fan_level", integer(s.fan_level)},
      {"setpoint", s.setpoint ? number(*s.setpoint) : "null"},
      {"alarm", on_off(s.alarm)},
      {"alarms", alarms},
      {"alarm_code", integer(s.alarm_code)},
      {"pellets_low", on_off(s.pellets_low)},
      {"schedule", on_off(s.schedule)},
      {"week", week(s.week)},
      {"panel_link", on_off(s.panel_link)},
      {"stove_clock", text(s.stove_clock)},
      {"clock_offset", integer(s.clock_offset)},
      {"exhaust_fan_speed", integer(s.exhaust_fan_speed)},
      {"board_temperature", integer(s.board_temperature)},
      {"auger", on_off(s.auger)},
      {"auger_run_time", number(s.auger_run_time)},
  };
  std::string out = "{";
  for (size_t i = 0; i < fields.size(); i++)
    out += (i ? ", " : "") + quoted(fields[i].first) + ": " + fields[i].second;
  return out + "}";
}

}  // namespace

int main(int argc, char **argv) {
  if (argc != 3) {
    std::cerr << "usage: replay CAPTURE LOCAL_WEEK_MINUTE\n";
    return 2;
  }
  const int local = std::stoi(argv[2]);
  std::ifstream in(argv[1]);
  if (!in) {
    std::cerr << argv[1] << ": cannot be read\n";
    return 1;
  }
  FrameParser parser;
  Stove stove;
  std::optional<double> last;
  double last_frame = 0.0;
  std::string line;
  for (int number = 1; std::getline(in, line); number++) {
    const size_t first = line.find_first_not_of(" \t\r\n");
    if (first == std::string::npos || line[first] == '#')
      continue;
    const size_t end = line.find_last_not_of(" \t\r\n");
    const std::string content = line.substr(first, end - first + 1);
    const size_t space = content.find(' ');
    double time;
    std::vector<uint8_t> data;
    try {
      time = std::stod(content.substr(0, space));
      data = hex_bytes(space == std::string::npos ? "" : content.substr(space + 1));
    } catch (const std::logic_error &) {
      std::cerr << argv[1] << ":" << number << ": not a capture line\n";
      return 1;
    }
    if (last && time - *last > GAP_MS / 1000.0)
      parser.gap();
    last = time;
    for (const Frame &frame : parser.feed(data.data(), data.size())) {
      stove.observe(frame, time);
      std::cout << json(stove.state(time, local)) << "\n";
      last_frame = time;
    }
  }
  std::cout << json(stove.state(last_frame + LINK_TIMEOUT + 1, local)) << "\n";
  return 0;
}
