#include "engine/workers/remote_event_gate.h"
#include <gtest/gtest.h>

namespace spatial::engine {
namespace {
using namespace std::chrono_literals;
using G = RemoteEventGate;
using K = RemoteEventKind;
using A = RemoteAdmission;
const G::Time t{};

A Send(G& g, const RemoteAttemptId& id, std::uint64_t seq, K kind,
       G::Time time, bool verified = false) {
  return g.Admit({id,1,seq,kind},id.worker_id,10,time,verified);
}

TEST(RemoteEventGate, OrderingAndReplay) {
  G g("epoch",5s);
  auto a=g.Begin("task","pc1",t).value();
  EXPECT_EQ(Send(g,a,1,K::kProgress,t),A::kInvalid);
  EXPECT_EQ(Send(g,a,1,K::kAccepted,t),A::kAccepted);
  EXPECT_EQ(Send(g,a,1,K::kHeartbeat,t+1s),A::kStale);
  EXPECT_EQ(Send(g,a,3,K::kHeartbeat,t+1s),A::kInvalid);
  EXPECT_EQ(Send(g,a,2,K::kAccepted,t+1s),A::kInvalid);
  EXPECT_EQ(Send(g,a,2,K::kProgress,t+1s),A::kAccepted);
}

TEST(RemoteEventGate, PeerVersionAndSize) {
  G g("epoch",5s);
  auto a=g.Begin("task","pc1",t).value();
  EXPECT_EQ(g.Admit({a,2,1,K::kHeartbeat},"pc1",10,t),A::kInvalid);
  EXPECT_EQ(g.Admit({a,1,1,K::kHeartbeat},"pc2",10,t),A::kInvalid);
  EXPECT_EQ(g.Admit({a,1,1,K::kHeartbeat},"pc1",G::kMaxEnvelopeBytes+1,t),A::kInvalid);
  EXPECT_EQ(g.Admit({a,1,1,K::kHeartbeat},"pc1",0,t),A::kInvalid);
  EXPECT_EQ(Send(g,a,1,K::kAccepted,t),A::kAccepted);
}

TEST(RemoteEventGate, VerifiedCompletionIsSingleUse) {
  G g("epoch",5s);
  auto a=g.Begin("task","pc1",t).value();
  EXPECT_EQ(Send(g,a,1,K::kCompleted,t,true),A::kInvalid);
  EXPECT_EQ(Send(g,a,1,K::kAccepted,t),A::kAccepted);
  EXPECT_EQ(Send(g,a,2,K::kHeartbeat,t+4s),A::kAccepted);
  EXPECT_EQ(Send(g,a,3,K::kCompleted,t+5s),A::kNeedsVerifiedOutputs);
  EXPECT_EQ(Send(g,a,3,K::kCompleted,t+6s,true),A::kTerminal);
  EXPECT_EQ(Send(g,a,3,K::kCompleted,t+6s,true),A::kStale);
}

TEST(RemoteEventGate, ExpirationRequiresExplicitReconciliation) {
  G g("epoch",5s);
  auto a=g.Begin("task","pc1",t).value();
  EXPECT_EQ(Send(g,a,1,K::kAccepted,t),A::kAccepted);
  EXPECT_EQ(Send(g,a,2,K::kCompleted,t+4s),A::kNeedsVerifiedOutputs);
  EXPECT_FALSE(g.Begin("task","pc2",t+5s));
  EXPECT_EQ(Send(g,a,2,K::kCompleted,t+5s,true),A::kStale);
  EXPECT_EQ(g.Expire(t+5s),a);
  EXPECT_FALSE(g.Expire(t+5s));
  auto b=g.Begin("task","pc2",t+5s).value();
  EXPECT_EQ(Send(g,a,2,K::kHeartbeat,t+5s),A::kStale);
  EXPECT_EQ(Send(g,b,1,K::kFailed,t+5s),A::kTerminal);
}

TEST(RemoteEventGate, CancellationAndRestart) {
  G g("epoch",5s), h("restart",5s);
  auto a=g.Begin("task","pc1",t).value();
  auto b=h.Begin("task","pc1",t).value();
  EXPECT_EQ(Send(h,a,1,K::kAccepted,t),A::kStale);
  EXPECT_TRUE(g.Revoke(a));
  EXPECT_EQ(Send(g,a,1,K::kFailed,t),A::kStale);
  EXPECT_EQ(Send(h,b,1,K::kCancelled,t),A::kTerminal);
  EXPECT_FALSE(h.Revoke(b));
}
}  // namespace
}  // namespace spatial::engine
