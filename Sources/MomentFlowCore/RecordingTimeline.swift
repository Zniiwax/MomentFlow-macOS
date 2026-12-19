import CoreMedia

enum RecordingTrack { case screen, system, mic }

struct RecordingTimeline<Sample> {
    typealias Packet = (sample: Sample, track: RecordingTrack, time: CMTime)
    private var pending: [Packet] = []
    private var latest: [RecordingTrack: CMTime] = [:]

    // Bound retained audio buffers even if the selected window never produces a frame.
    mutating func buffer(_ sample: Sample, track: RecordingTrack, time: CMTime) {
        if pending.count == 256 { pending.removeFirst() }
        pending.append((sample, track, time))
    }

    mutating func drain() -> [Packet] {
        defer { pending.removeAll() }
        return pending.sorted { $0.time < $1.time }
    }

    mutating func accepts(_ track: RecordingTrack, time: CMTime, duration: CMTime, start: CMTime) -> Bool {
        guard time.isNumeric else { return false }
        // Keep a packet crossing zero so AVAssetWriter can trim its leading samples.
        if time < start && (!duration.isNumeric || time + duration <= start) { return false }
        if let previous = latest[track], time <= previous { return false }
        latest[track] = time
        return true
    }
}
