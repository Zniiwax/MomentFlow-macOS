import XCTest
import CoreMedia
@testable import MomentFlowCore

final class RecordingTimelineTests: XCTestCase {
    private func ms(_ n: Int64) -> CMTime { CMTime(value: n, timescale: 1000) }

    func testColdStartAudioBeforeFirstScreenFrame() {
        var timeline = RecordingTimeline<Int>()
        timeline.buffer(110, track: .mic, time: ms(110))
        timeline.buffer(80, track: .system, time: ms(80))
        timeline.buffer(95, track: .system, time: ms(95))
        let packets = timeline.drain()
        XCTAssertEqual(packets.map { $0.sample }, [80, 95, 110])
        XCTAssertEqual(packets.filter {
            timeline.accepts($0.track, time: $0.time, duration: ms(10), start: ms(100))
        }.map { $0.sample }, [95, 110])
        XCTAssertTrue(timeline.drain().isEmpty)
    }

    func testTrackOrderIsIndependent() {
        var t = RecordingTimeline<Int>()
        XCTAssertTrue(t.accepts(.screen, time: ms(200), duration: .invalid, start: .zero))
        XCTAssertTrue(t.accepts(.system, time: ms(150), duration: ms(10), start: .zero))
        for time in [ms(150), ms(120), .invalid] {
            XCTAssertFalse(t.accepts(.system, time: time, duration: ms(10), start: .zero))
        }
    }

    func testBoundedStartup() {
        var t = RecordingTimeline<Int>()
        for i in 0..<500 { t.buffer(i, track: .mic, time: ms(Int64(i))) }
        XCTAssertEqual(t.drain().map { $0.sample }, Array(244..<500))
    }

    func testModeTitles() {
        for (base, title) in [(MediaSelection.videoOnly, "Screen"), (.audioOnly, "System Audio"),
                              (.videoWithAudio, "Screen + System Audio")] {
            XCTAssertEqual(base.modeTitle, title)
            var withMic = base
            withMic.microphone = true
            XCTAssertEqual(withMic.modeTitle, title + " + Mic")
        }
    }
}
