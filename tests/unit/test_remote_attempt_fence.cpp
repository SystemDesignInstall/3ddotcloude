#include "engine/workers/remote_attempt_fence.h"
#include <gtest/gtest.h>

namespace spatial::engine {
namespace {
using namespace std::chrono_literals;
using F = RemoteAttemptFence;
const F::Time t{};

TEST(RemoteAttemptFence, ExpirationRetryAndLateCompletion) {
  F f("boot1");
  auto a=f.Issue("task","pc1",t,5s).value();
  EXPECT_FALSE(f.Issue("other","pc2",t,5s));
  EXPECT_TRUE(f.Accepts(a,t+4s));
  EXPECT_FALSE(f.Accepts(a,t+5s));
  EXPECT_FALSE(f.Renew(a,t+5s,5s));
  auto b=f.Issue("task","pc2",t+5s,5s).value();
  EXPECT_FALSE(f.Complete(a,t+5s));
  EXPECT_FALSE(f.Revoke(a));
  EXPECT_TRUE(f.Complete(b,t+6s));
  EXPECT_FALSE(f.Complete(b,t+6s));
}

TEST(RemoteAttemptFence, HeartbeatExtendsButNeverShortensDeadline) {
  F f("boot1");
  auto a=f.Issue("task","pc1",t,5s).value();
  EXPECT_TRUE(f.Renew(a,t+4s,5s));
  EXPECT_TRUE(f.Renew(a,t+5s,1s));
  EXPECT_TRUE(f.Accepts(a,t+8s));
  EXPECT_FALSE(f.Accepts(a,t+9s));
}

TEST(RemoteAttemptFence, RestartCancellationAndGeneration) {
  F f("boot1"), g("boot2");
  auto a=f.Issue("task","pc1",t,5s).value();
  auto b=g.Issue("task","pc1",t,5s).value();
  EXPECT_FALSE(g.Accepts(a,t));
  EXPECT_TRUE(g.Accepts(b,t));
  EXPECT_TRUE(g.Revoke(b));
  EXPECT_FALSE(g.Complete(b,t));
  auto c=g.Issue("task","pc1",t,5s).value();
  EXPECT_GT(c.generation,b.generation);
  EXPECT_FALSE(g.Accepts(b,t));
}

TEST(RemoteAttemptFence, WrongTaskOrWorkerRejected) {
  F f("epoch");
  auto a=f.Issue("task","pc1",t,5s).value();
  auto bad=a;
  bad.worker_id="pc2";
  EXPECT_FALSE(f.Accepts(bad,t));
  bad=a;
  bad.task_id="other";
  EXPECT_FALSE(f.Complete(bad,t));
  EXPECT_TRUE(f.Accepts(a,t));
}

TEST(RemoteAttemptFence, InvalidInputsAndClockRegression) {
  EXPECT_THROW(F(""),std::invalid_argument);
  F f("epoch");
  EXPECT_THROW(f.Issue("task","pc1",t,0ms),std::invalid_argument);
  EXPECT_THROW(f.Issue("task","pc1",t,2h),std::invalid_argument);
  EXPECT_THROW(f.Issue("","pc1",t,5s),std::invalid_argument);
  auto a=f.Issue("task","pc1",t,5s).value();
  EXPECT_TRUE(f.Accepts(a,t+1s));
  EXPECT_THROW(f.Accepts(a,t),std::invalid_argument);
}

TEST(RemoteAttemptFence, DeadlineOverflowRejected) {
  F f("epoch");
  EXPECT_THROW(f.Issue("task","pc1",F::Time::max(),5s),std::overflow_error);
}
}  // namespace
}  // namespace spatial::engine
