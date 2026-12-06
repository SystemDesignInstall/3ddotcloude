#pragma once

// Transport-independent remote attempt admission guard. Owned by one
// executor on the controller; never a scheduler or an authentication layer.
#include <chrono>
#include <cstdint>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>

namespace spatial::engine {

struct RemoteAttemptId {
  std::string controller_epoch;
  std::string task_id;
  std::string worker_id;
  std::uint64_t generation = 0;
  bool operator==(const RemoteAttemptId&) const = default;
};

class RemoteAttemptFence {
 public:
  using Clock = std::chrono::steady_clock;
  using Time = Clock::time_point;
  using Duration = std::chrono::milliseconds;

  // Epoch must be fresh for each controller lifetime, including restart.
  // The caller supplies it; it is an identity, not a credential.
  explicit RemoteAttemptFence(std::string epoch) : epoch_(std::move(epoch)) {
    if (epoch_.empty()) throw std::invalid_argument("empty controller epoch");
  }
  RemoteAttemptFence(const RemoteAttemptFence&) = delete;
  RemoteAttemptFence& operator=(const RemoteAttemptFence&) = delete;

  // One live attempt per executor. An expired attempt can be replaced;
  // the scheduler alone decides whether that task should be retried.
  std::optional<RemoteAttemptId> Issue(std::string task, std::string worker,
                                      Time now, Duration ttl) {
    Observe(now);
    const auto deadline = Deadline(now, ttl);
    if (task.empty() || worker.empty()) throw std::invalid_argument("empty attempt identity");
    if (active_ && now < active_->deadline) return std::nullopt;
    if (generation_ == std::numeric_limits<std::uint64_t>::max()) {
      throw std::overflow_error("attempt generation exhausted");
    }
    RemoteAttemptId id{epoch_, std::move(task), std::move(worker), ++generation_};
    active_ = Active{id, deadline};
    return id;
  }

  bool Accepts(const RemoteAttemptId& id, Time now) {
    Observe(now);
    return active_ && active_->id == id && now < active_->deadline;
  }

  // Only an authenticated heartbeat for the exact live attempt may renew.
  // Expiration is exclusive: an attempt at its deadline cannot revive.
  bool Renew(const RemoteAttemptId& id, Time now, Duration ttl) {
    if (!Accepts(id, now)) return false;
    const auto deadline = Deadline(now, ttl);
    if (deadline > active_->deadline) active_->deadline = deadline;
    return true;
  }

  // Terminal admission is single-use. The future executor must serialize
  // admission with result publication, after staging/hash validation.
  bool Complete(const RemoteAttemptId& id, Time now) {
    if (!Accepts(id, now)) return false;
    active_.reset();
    return true;
  }

  // Cancellation or transport loss invalidates just this generation.
  bool Revoke(const RemoteAttemptId& id) {
    if (!active_ || active_->id != id) return false;
    active_.reset();
    return true;
  }

 private:
  struct Active { RemoteAttemptId id; Time deadline; };

  void Observe(Time now) {
    if (last_now_ && now < *last_now_) throw std::invalid_argument("controller clock moved backwards");
    last_now_ = now;
  }

  static Time Deadline(Time now, Duration ttl) {
    if (ttl <= Duration::zero() || ttl > std::chrono::hours(1)) {
      throw std::invalid_argument("invalid attempt TTL");
    }
    const auto duration = std::chrono::duration_cast<Clock::duration>(ttl);
    if (duration <= Clock::duration::zero() || now > Time::max() - duration) {
      throw std::overflow_error("attempt deadline overflow");
    }
    return now + duration;
  }

  std::string epoch_;
  std::uint64_t generation_ = 0;
  std::optional<Time> last_now_;
  std::optional<Active> active_;
};

}  // namespace spatial::engine
