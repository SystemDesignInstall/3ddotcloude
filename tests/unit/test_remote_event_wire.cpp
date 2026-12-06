#include "engine/workers/remote_event_wire.h"
#include <gtest/gtest.h>

namespace spatial::engine::remote_wire {
namespace {
using namespace std::chrono_literals;
RemoteEventEnvelope Sample() {
  return {{"epoch-1","task-1","pc-1",1},1,1,RemoteEventKind::kAccepted};
}

TEST(RemoteEventWire, RoundTripAllKindsAndBinaryPayload) {
  auto e=Sample();
  const std::string payload("a\0b",3);
  for (const auto k : {RemoteEventKind::kAccepted,RemoteEventKind::kHeartbeat,
                       RemoteEventKind::kProgress,RemoteEventKind::kLog,
                       RemoteEventKind::kCompleted,RemoteEventKind::kFailed,
                       RemoteEventKind::kCancelled}) {
    e.kind=k;
    auto bytes=Encode(e,payload).value();
    auto decoded=Decode(bytes).value();
    EXPECT_EQ(decoded.event.attempt,e.attempt);
    EXPECT_EQ(decoded.event.version,e.version);
    EXPECT_EQ(decoded.event.sequence,e.sequence);
    EXPECT_EQ(decoded.event.kind,k);
    EXPECT_EQ(decoded.payload,payload);
    EXPECT_EQ(BodyLength(std::string_view(bytes).substr(0,4)),bytes.size()-4);
  }
}

TEST(RemoteEventWire, RejectTruncationAndCoalescedFrames) {
  const auto bytes=Encode(Sample(),"abc").value();
  for (std::size_t n=0;n<bytes.size();++n)
    EXPECT_FALSE(Decode(std::string_view(bytes).substr(0,n)));
  EXPECT_FALSE(Decode(bytes+bytes));
}

TEST(RemoteEventWire, RejectMalformedHeader) {
  const auto bytes=Encode(Sample(),"abc").value();
  for (const auto index : {4u,8u,12u,13u,21u,31u}) {
    auto bad=bytes;
    bad[index]=index==31u?'/':index==8u?2:0;
    EXPECT_FALSE(Decode(bad)) << index;
  }
  auto bad=bytes;
  bad[29]=static_cast<char>(255);
  bad[30]=static_cast<char>(255);
  EXPECT_FALSE(Decode(bad));
}

TEST(RemoteEventWire, LimitsAndInvalidIdentities) {
  auto e=Sample();
  const auto overhead=Encode(e,"")->size()-4;
  std::string payload(RemoteEventGate::kMaxEnvelopeBytes-overhead,'x');
  EXPECT_EQ(Decode(Encode(e,payload).value())->payload,payload);
  payload.push_back('x');
  EXPECT_FALSE(Encode(e,payload));
  EXPECT_FALSE(BodyLength(std::string(4,static_cast<char>(255))));
  e.attempt.worker_id=std::string(129,'x');
  EXPECT_FALSE(Encode(e,""));
  e=Sample();e.sequence=0;
  EXPECT_FALSE(Encode(e,""));
}

TEST(RemoteEventWire, GateAdmissionAndVerifiedCompletion) {
  RemoteEventGate g("epoch-1",5s);
  auto id=g.Begin("task-1","pc-1",{}).value();
  RemoteEventEnvelope e{id,1,1,RemoteEventKind::kAccepted};
  auto bytes=Encode(e,"").value();
  auto decoded=Decode(bytes).value();
  EXPECT_EQ(g.Admit(decoded.event,"pc-1",bytes.size()-4,{}),RemoteAdmission::kAccepted);
  EXPECT_EQ(g.Admit(decoded.event,"pc-1",bytes.size()-4,{}),RemoteAdmission::kStale);
  e.sequence=2;e.kind=RemoteEventKind::kCompleted;
  bytes=Encode(e,"").value();decoded=Decode(bytes).value();
  EXPECT_EQ(g.Admit(decoded.event,"pc-1",bytes.size()-4,{},false),RemoteAdmission::kNeedsVerifiedOutputs);
  EXPECT_EQ(g.Admit(decoded.event,"pc-1",bytes.size()-4,{},true),RemoteAdmission::kTerminal);
  EXPECT_EQ(g.Admit(decoded.event,"pc-1",bytes.size()-4,{},true),RemoteAdmission::kStale);
}
}  // namespace
}  // namespace spatial::engine::remote_wire
