#pragma once

// Admission for decoded remote envelopes, not a network parser or authenticator.
#include "engine/workers/remote_attempt_fence.h"
#include <cstddef>
#include <string_view>

namespace spatial::engine {

enum class RemoteEventKind { kAccepted, kHeartbeat, kProgress, kLog,
                             kCompleted, kFailed, kCancelled };
enum class RemoteAdmission { kAccepted, kTerminal, kStale, kInvalid,
                             kNeedsVerifiedOutputs };
struct RemoteEventEnvelope {
  RemoteAttemptId attempt;
  std::uint32_t version = 1;
  std::uint64_t sequence = 0;
  RemoteEventKind kind = RemoteEventKind::kHeartbeat;
};

// Single controller owner. The transport must authenticate peer identity,
// enforce the byte cap BEFORE decoding, and serialize all calls. No CAS writes.
class RemoteEventGate {
 public:
  using Time = RemoteAttemptFence::Time;
  using Duration = RemoteAttemptFence::Duration;
  static constexpr std::size_t kMaxEnvelopeBytes = 1024 * 1024;

  explicit RemoteEventGate(std::string epoch, Duration ttl)
      : fence_(std::move(epoch)), ttl_(ttl) {
    if (ttl <= Duration::zero() || ttl > std::chrono::hours(1))
      throw std::invalid_argument("invalid remote event TTL");
  }

  std::optional<RemoteAttemptId> Begin(std::string task, std::string worker, Time now) {
    if (active_) return std::nullopt;  // expire/revoke explicitly before retry
    active_ = fence_.Issue(std::move(task), std::move(worker), now, ttl_);
    last_ = 0;
    accepted_ = false;
    return active_;
  }

  // peer is supplied by the authenticated channel, not the envelope. Size is
  // measured by the decoder. verified is a controller-owned decision, never
  // a boolean supplied by the remote worker. A completion requiring validation
  // does not consume sequence or renew the lease; retry it after validation.
  RemoteAdmission Admit(const RemoteEventEnvelope& event, std::string_view peer,
                        std::size_t decoded_bytes, Time now, bool verified = false) {
    if (!active_ || event.attempt != *active_ || !fence_.Accepts(event.attempt, now))
      return RemoteAdmission::kStale;
    if (peer != active_->worker_id || event.version != 1 || decoded_bytes == 0 ||
        decoded_bytes > kMaxEnvelopeBytes || last_ == std::numeric_limits<std::uint64_t>::max())
      return RemoteAdmission::kInvalid;
    if (event.sequence <= last_) return RemoteAdmission::kStale;
    if (event.sequence != last_ + 1) return RemoteAdmission::kInvalid;
    switch (event.kind) {
      case RemoteEventKind::kAccepted:
        if (accepted_) return RemoteAdmission::kInvalid;
        accepted_ = true;
        break;
      case RemoteEventKind::kHeartbeat:
        if (!fence_.Renew(event.attempt, now, ttl_)) return RemoteAdmission::kStale;
        break;
      case RemoteEventKind::kProgress:
      case RemoteEventKind::kLog:
        if (!accepted_) return RemoteAdmission::kInvalid;
        break;
      case RemoteEventKind::kCompleted:
        if (!accepted_) return RemoteAdmission::kInvalid;
        if (!verified) return RemoteAdmission::kNeedsVerifiedOutputs;
        return Terminal(event.attempt, now);
      case RemoteEventKind::kFailed:
      case RemoteEventKind::kCancelled:
        return Terminal(event.attempt, now);
      default:
        return RemoteAdmission::kInvalid;
    }
    last_ = event.sequence;
    return RemoteAdmission::kAccepted;
  }

  // Returns the expired attempt once, so the executor can report a recoverable
  // failure to the existing scheduler. This helper never retries tasks.
  std::optional<RemoteAttemptId> Expire(Time now) {
    if (!active_ || fence_.Accepts(*active_, now)) return std::nullopt;
    auto id = *active_;
    Revoke(id);
    return id;
  }

  bool Revoke(const RemoteAttemptId& id) {
    if (!active_ || *active_ != id || !fence_.Revoke(id)) return false;
    active_.reset();
    return true;
  }

 private:
  RemoteAdmission Terminal(const RemoteAttemptId& id, Time now) {
    if (!fence_.Complete(id, now)) return RemoteAdmission::kStale;
    active_.reset();
    return RemoteAdmission::kTerminal;
  }

  RemoteAttemptFence fence_;
  Duration ttl_;
  std::optional<RemoteAttemptId> active_;
  std::uint64_t last_ = 0;
  bool accepted_ = false;
};

}  // namespace spatial::engine
