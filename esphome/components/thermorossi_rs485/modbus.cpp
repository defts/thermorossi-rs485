#include "modbus.h"

namespace esphome {
namespace thermorossi_rs485 {

namespace {

constexpr size_t MAX_FRAME = 5 + 255 + 1;  // longer than any frame

uint16_t word(const std::vector<uint8_t> &data, size_t at) {
  return static_cast<uint16_t>(data[at] << 8 | data[at + 1]);
}

std::vector<uint16_t> words(const std::vector<uint8_t> &data, size_t from, size_t to) {
  std::vector<uint16_t> values;
  for (size_t at = from; at + 1 < to; at += 2)
    values.push_back(word(data, at));
  return values;
}

void append_word(std::vector<uint8_t> &out, uint16_t value) {
  out.push_back(static_cast<uint8_t>(value >> 8));
  out.push_back(static_cast<uint8_t>(value & 0xFF));
}

std::vector<uint8_t> with_crc(std::vector<uint8_t> body) {
  const uint16_t crc = crc16(body.data(), body.size());
  body.push_back(static_cast<uint8_t>(crc & 0xFF));
  body.push_back(static_cast<uint8_t>(crc >> 8));
  return body;
}

bool crc_ok(const uint8_t *frame, size_t length) {
  return length >= 4 && crc16(frame, length - 2) == (frame[length - 2] | frame[length - 1] << 8);
}

}  // namespace

uint16_t crc16(const uint8_t *data, size_t length) {
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < length; i++) {
    crc ^= data[i];
    for (int bit = 0; bit < 8; bit++)
      crc = (crc & 1) ? (crc >> 1) ^ 0xA001 : crc >> 1;
  }
  return crc;
}

std::vector<uint8_t> read_response(uint8_t address, const std::vector<uint16_t> &values) {
  std::vector<uint8_t> body{address, READ_HOLDING, static_cast<uint8_t>(2 * values.size())};
  for (uint16_t value : values)
    append_word(body, value);
  return with_crc(body);
}

std::vector<uint8_t> write_response(uint8_t address, uint16_t start, uint16_t count) {
  std::vector<uint8_t> body{address, WRITE_MULTIPLE};
  append_word(body, start);
  append_word(body, count);
  return with_crc(body);
}

std::vector<Frame> FrameParser::feed(const uint8_t *data, size_t length) {
  this->buf_.insert(this->buf_.end(), data, data + length);
  std::vector<Frame> frames;
  while (!this->buf_.empty()) {
    std::optional<Frame> frame;
    if (!this->next_(frame))
      break;
    if (!frame) {
      this->buf_.erase(this->buf_.begin());
      this->dropped_++;
      continue;
    }
    this->buf_.erase(this->buf_.begin(), this->buf_.begin() + frame->raw.size());
    this->last_ = *frame;
    frames.push_back(std::move(*frame));
  }
  return frames;
}

void FrameParser::gap() {
  this->dropped_ += this->buf_.size();
  this->buf_.clear();
}

// Whether the start of the buffer is decided: a frame, or none (its first byte is to drop).
// Undecided when more bytes are needed to tell.
bool FrameParser::next_(std::optional<Frame> &frame) const {
  const size_t size = this->buf_.size();
  if (size < 2)
    return false;
  const uint8_t address = this->buf_[0];
  if (address < 1 || address > 247)
    return true;
  for (const Candidate &candidate : this->candidates_(address, this->buf_[1])) {
    if (!candidate.length || size < *candidate.length) {
      if (size >= MAX_FRAME)
        continue;
      return false;
    }
    if (crc_ok(this->buf_.data(), *candidate.length)) {
      frame = this->build_(candidate.builder, *candidate.length);
      if (frame)
        return true;
    }
  }
  return true;
}

// The lengths a frame starting here can have, the likeliest first.
std::vector<FrameParser::Candidate> FrameParser::candidates_(uint8_t address, uint8_t function) const {
  const size_t size = this->buf_.size();
  const bool follows = this->last_ && this->last_->address == address && this->last_->function == function;
  const auto after = [&](Kind kind) { return follows && this->last_->kind == kind; };
  if (function == READ_HOLDING) {
    const Candidate response{size > 2 ? std::optional<size_t>(5 + this->buf_[2]) : std::nullopt,
                             Builder::READ_RESPONSE};
    const Candidate request{8, Builder::READ_REQUEST};
    if (after(Kind::READ_REQUEST))
      return {response, request};
    return {request, response};
  }
  if (function == WRITE_MULTIPLE) {
    const Candidate request{size > 6 ? std::optional<size_t>(9 + this->buf_[6]) : std::nullopt,
                            Builder::WRITE_REQUEST};
    const Candidate response{8, Builder::WRITE_RESPONSE};
    if (after(Kind::WRITE_REQUEST))
      return {response, request};
    return {request, response};
  }
  if (function == WRITE_SINGLE)
    return {{8, after(Kind::WRITE_REQUEST) ? Builder::SINGLE_RESPONSE : Builder::SINGLE_REQUEST}};
  if (function & 0x80)
    return {{5, Builder::EXCEPTION}};
  return {};
}

std::optional<Frame> FrameParser::build_(Builder builder, size_t length) const {
  Frame frame{{this->buf_.begin(), this->buf_.begin() + length}, Kind::EXCEPTION, this->buf_[0], this->buf_[1], {}, 0,
              {}};
  const std::vector<uint8_t> &raw = frame.raw;
  switch (builder) {
    case Builder::READ_REQUEST:
      frame.count = word(raw, 4);
      if (frame.count < 1 || frame.count > 125)
        return {};
      frame.kind = Kind::READ_REQUEST;
      frame.start = word(raw, 2);
      return frame;
    case Builder::READ_RESPONSE: {
      const uint8_t size = raw[2];
      if (size % 2)
        return {};
      const std::optional<Frame> &last = this->last_;
      if (last && last->kind == Kind::READ_REQUEST && last->address == raw[0] && last->count * 2 == size)
        frame.start = last->start;
      frame.kind = Kind::READ_RESPONSE;
      frame.values = words(raw, 3, length - 2);
      frame.count = static_cast<uint16_t>(frame.values.size());
      return frame;
    }
    case Builder::WRITE_REQUEST:
      frame.count = word(raw, 4);
      if (frame.count < 1 || frame.count > 123 || raw[6] != 2 * frame.count)
        return {};
      frame.kind = Kind::WRITE_REQUEST;
      frame.start = word(raw, 2);
      frame.values = words(raw, 7, length - 2);
      return frame;
    case Builder::WRITE_RESPONSE:
      frame.count = word(raw, 4);
      if (frame.count < 1 || frame.count > 123)
        return {};
      frame.kind = Kind::WRITE_RESPONSE;
      frame.start = word(raw, 2);
      return frame;
    case Builder::SINGLE_REQUEST:
      frame.kind = Kind::WRITE_REQUEST;
      frame.start = word(raw, 2);
      frame.count = 1;
      frame.values = {word(raw, 4)};
      return frame;
    case Builder::SINGLE_RESPONSE:
      frame.kind = Kind::WRITE_RESPONSE;
      frame.start = word(raw, 2);
      frame.count = 1;
      return frame;
    case Builder::EXCEPTION:
      return frame;
  }
  return {};
}

}  // namespace thermorossi_rs485
}  // namespace esphome
