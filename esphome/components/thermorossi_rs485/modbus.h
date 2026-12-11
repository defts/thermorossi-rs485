// Modbus RTU frames: the CRC, and cutting the bytes of the bus into frames.
//
// The bytes of a request and of its answer follow each other with no marker but a short silence.
// Frames are cut by their length and their CRC instead; the frame just seen tells which of two
// possible lengths to try first. Mirrors src/thermorossi_rs485/modbus.py.
#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <vector>

namespace esphome {
namespace thermorossi_rs485 {

constexpr uint8_t READ_HOLDING = 3;
constexpr uint8_t WRITE_SINGLE = 6;
constexpr uint8_t WRITE_MULTIPLE = 16;

// Bytes further apart than this belong to different frames.
constexpr uint32_t GAP_MS = 50;

uint16_t crc16(const uint8_t *data, size_t length);

enum class Kind { READ_REQUEST, READ_RESPONSE, WRITE_REQUEST, WRITE_RESPONSE, EXCEPTION };

// One frame of the bus. `start` is the first register concerned; for a read response it comes
// from the request it answers, and is empty when that request was not seen. `values` are the
// registers carried: by a write request, or by a read response.
struct Frame {
  std::vector<uint8_t> raw;
  Kind kind;
  uint8_t address;
  uint8_t function;
  std::optional<uint16_t> start;
  uint16_t count{0};
  std::vector<uint16_t> values;
};

std::vector<uint8_t> read_response(uint8_t address, const std::vector<uint16_t> &values);
std::vector<uint8_t> write_response(uint8_t address, uint16_t start, uint16_t count);

// Cuts a stream of bytes into frames. `feed` takes the bytes as they come and returns the frames
// they complete. Bytes that start no valid frame are dropped one by one and counted.
class FrameParser {
 public:
  std::vector<Frame> feed(const uint8_t *data, size_t length);
  // The line went silent: what is left can no longer be completed. The last frame still tells
  // what may come next: a slave can take its time to answer.
  void gap();
  size_t dropped() const { return this->dropped_; }
  // Bytes waiting for the rest of their frame.
  size_t buffered() const { return this->buf_.size(); }

 protected:
  enum class Builder { READ_REQUEST, READ_RESPONSE, WRITE_REQUEST, WRITE_RESPONSE, SINGLE_REQUEST,
                       SINGLE_RESPONSE, EXCEPTION };
  struct Candidate {
    std::optional<size_t> length;  // empty: not known from the bytes so far
    Builder builder;
  };

  bool next_(std::optional<Frame> &frame) const;
  std::vector<Candidate> candidates_(uint8_t address, uint8_t function) const;
  std::optional<Frame> build_(Builder builder, size_t length) const;

  std::vector<uint8_t> buf_;
  std::optional<Frame> last_;
  size_t dropped_{0};
};

}  // namespace thermorossi_rs485
}  // namespace esphome
