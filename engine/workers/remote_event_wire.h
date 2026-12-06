#pragma once

// Draft remote framing. The opaque body is not interpreted or authorized here.
#include "engine/workers/remote_event_gate.h"
#include <array>
#include <span>
#include <string_view>

namespace spatial::engine::remote_wire {

struct EventFrame {
  RemoteEventEnvelope event;
  std::string payload;
};

inline constexpr std::size_t kMaxIdBytes = 128;
inline constexpr std::size_t kFixedBytes = 31;  // magic, version, kind, generation, sequence, 3 lengths

inline bool ValidId(std::string_view s) {
  if (s.empty() || s.size() > kMaxIdBytes) return false;
  for (const char c : s) {
    if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
          (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.')) return false;
  }
  return true;
}

// Explicit wire values; do not depend on the C++ enum's underlying value.
inline std::uint8_t KindCode(RemoteEventKind kind) {
  switch (kind) {
    case RemoteEventKind::kAccepted: return 1;
    case RemoteEventKind::kHeartbeat: return 2;
    case RemoteEventKind::kProgress: return 3;
    case RemoteEventKind::kLog: return 4;
    case RemoteEventKind::kCompleted: return 5;
    case RemoteEventKind::kFailed: return 6;
    case RemoteEventKind::kCancelled: return 7;
  }
  return 0;
}

inline std::optional<RemoteEventKind> DecodeKind(std::uint64_t code) {
  switch (code) {
    case 1: return RemoteEventKind::kAccepted;
    case 2: return RemoteEventKind::kHeartbeat;
    case 3: return RemoteEventKind::kProgress;
    case 4: return RemoteEventKind::kLog;
    case 5: return RemoteEventKind::kCompleted;
    case 6: return RemoteEventKind::kFailed;
    case 7: return RemoteEventKind::kCancelled;
    default: return std::nullopt;
  }
}

inline void AppendLE(std::string& out, std::uint64_t value, unsigned bytes) {
  for (unsigned i = 0; i < bytes; ++i) {
    out.push_back(static_cast<char>(value & 0xffu));
    value >>= 8;
  }
}

// Transport reads exactly four prefix bytes, validates this BEFORE allocating
// body storage, then reads exactly that many bytes under an absolute deadline.
inline std::optional<std::size_t> BodyLength(std::string_view prefix) {
  if (prefix.size() != 4) return std::nullopt;
  std::uint32_t n = 0;
  for (unsigned i=0; i<4; ++i)
    n |= static_cast<std::uint32_t>(static_cast<unsigned char>(prefix[i])) << (8*i);
  if (n < kFixedBytes+3 || n > RemoteEventGate::kMaxEnvelopeBytes) return std::nullopt;
  return static_cast<std::size_t>(n);
}

inline std::optional<std::string> Encode(const RemoteEventEnvelope& event,
                                         std::string_view payload) {
  const auto& id=event.attempt;
  if (event.version != 1 || event.sequence == 0 || id.generation == 0 ||
      !ValidId(id.controller_epoch) || !ValidId(id.task_id) || !ValidId(id.worker_id) ||
      KindCode(event.kind) == 0) return std::nullopt;
  const auto overhead=kFixedBytes+id.controller_epoch.size()+id.task_id.size()+id.worker_id.size();
  if (payload.size() > RemoteEventGate::kMaxEnvelopeBytes-overhead) return std::nullopt;
  std::string out;
  out.reserve(4+overhead+payload.size());
  AppendLE(out,overhead+payload.size(),4);
  out.append("SPRE");
  AppendLE(out,event.version,4);
  AppendLE(out,KindCode(event.kind),1);
  AppendLE(out,id.generation,8);
  AppendLE(out,event.sequence,8);
  for (const auto* s : {&id.controller_epoch,&id.task_id,&id.worker_id}) {
    AppendLE(out,s->size(),2);
    out.append(*s);
  }
  out.append(payload);
  return out;
}

// Input must contain exactly one complete frame including the length prefix.
// This does not authenticate the sender or validate the opaque payload.
inline std::optional<EventFrame> Decode(std::string_view frame) {
  if (frame.size() < 4) return std::nullopt;
  const auto length=BodyLength(frame.substr(0,4));
  if (!length || frame.size()-4 != *length || frame.substr(4,4) != "SPRE") return std::nullopt;
  std::size_t at=8;
  auto read=[&](unsigned n) -> std::uint64_t {
    std::uint64_t value=0;
    for (unsigned i=0;i<n;++i)
      value |= static_cast<std::uint64_t>(static_cast<unsigned char>(frame[at++])) << (8*i);
    return value;
  };
  // BodyLength ensures all fixed fields fit before reading them.
  if (read(4) != 1) return std::nullopt;
  const auto kind=DecodeKind(read(1));
  const auto generation=read(8), sequence=read(8);
  if (!kind || generation == 0 || sequence == 0) return std::nullopt;
  std::array<std::string,3> ids;
  for (auto& id : ids) {
    if (frame.size()-at < 2) return std::nullopt;
    const auto size=static_cast<std::size_t>(read(2));
    if (size > frame.size()-at) return std::nullopt;
    const auto value=frame.substr(at,size);
    if (!ValidId(value)) return std::nullopt;
    id=value;
    at+=size;
  }
  return EventFrame{{{std::move(ids[0]),std::move(ids[1]),std::move(ids[2]),generation},1,sequence,*kind},
                    std::string(frame.substr(at))};
}

}  // namespace spatial::engine::remote_wire
