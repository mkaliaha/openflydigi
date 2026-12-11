// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"bytes"
	"context"
	"encoding/binary"
	"fmt"
	"math"
	"net"
	"testing"
	"time"
)

func dash(ts uint32) []byte {
	d := make([]byte, 324)
	d[0] = 1
	binary.LittleEndian.PutUint32(d[4:], ts)
	for off, v := range map[int]float32{8: 8000, 12: 900, 16: 4100, 96: -1.5, 256: 25} {
		binary.LittleEndian.PutUint32(d[off:], math.Float32bits(v))
	}
	d[315], d[316], d[318], d[319] = 230, 100, 10, 3
	return d
}

func TestDecode(t *testing.T) {
	d := dash(42)
	for _, n := range []int{311, 322, 323, 324, 331} {
		m, ok := Decode(append(d, make([]byte, 7)...)[:n])
		if ok != (n >= 323) {
			t.Fatal(n, ok)
		}
		if ok && (!m.Race || m.Timestamp != 42 || m.RPMRatio != .5125 || m.SpeedKMH != 90 || m.Accel != 230 || m.Brake != 100 || m.Handbrake != 10 || m.Gear != 3 || m.SlipRatio[3] != -1.5) {
			t.Fatal(m)
		}
	}
	for _, off := range []int{8, 28, 68, 84, 108, 140, 196, 248, 280} {
		d := dash(0)
		binary.LittleEndian.PutUint32(d[off:], math.Float32bits(float32(math.NaN())))
		if _, ok := Decode(d); ok {
			t.Fatal(off)
		}
	}
}

func TestFreshnessAndWrap(t *testing.T) {
	var s Stream
	now := time.Now()
	if _, ok := s.Latest(now); ok {
		t.Fatal("empty")
	}
	for _, ts := range []uint32{0xfffffffe, 1, 1} {
		if !s.Push(dash(ts), now) {
			t.Fatal(ts)
		}
	}
	if s.Push(dash(0xffffffff), now.Add(time.Second)) || s.Push(nil, now.Add(time.Second)) {
		t.Fatal("accepted stale or malformed data")
	}
	if _, ok := s.Latest(now.Add(500 * time.Millisecond)); !ok {
		t.Fatal("premature timeout")
	}
	if _, ok := s.Latest(now.Add(500*time.Millisecond + 1)); ok {
		t.Fatal("late timeout")
	}
	if !s.Push(dash(0), now) || !s.Push(dash(0xfffffffe), now) {
		t.Fatal("zero timestamp")
	}
}

func TestSelection(t *testing.T) {
	neutral := silence()
	l, r := neutral, neutral
	l[0], r[7] = 127, 129
	if s, b, on := Select(l, r); on || s != 0 || b != neutral {
		t.Fatal(s, b, on)
	}
	l[0], r[7] = 1, 255
	if s, b, on := Select(l, r); !on || s != 1 || b != r {
		t.Fatal(s, b, on)
	}
	l[0] = 0
	if s, b, on := Select(l, r); !on || s != 0 || b != l {
		t.Fatal(s, b, on)
	}
	if s, b, on := Select(l, l); !on || s != 2 || b != l {
		t.Fatal(s, b, on)
	}
	if got := Output(l, r, r, l, true); got[0] != 0x9c || got[1] != 0 || got[3] != 0 || got[23] != 255 {
		t.Fatal(got)
	}
}

func TestUDP(t *testing.T) {
	conn, err := Listen(0)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	addr := conn.LocalAddr().(*net.UDPAddr)
	if !addr.IP.IsLoopback() {
		t.Fatal(addr)
	}
	if other, err := Listen(addr.Port); err == nil {
		other.Close()
		t.Fatal("shared port")
	}
	send, err := net.DialUDP("udp4", nil, addr)
	if err != nil {
		t.Fatal(err)
	}
	defer send.Close()
	extended := append(dash(6), make([]byte, 700)...)
	for _, d := range [][]byte{{1}, dash(5), dash(3), append(dash(7), make([]byte, 701)...), extended} {
		if _, err = send.Write(d); err != nil {
			t.Fatal(err)
		}
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	seen := false
	var trace bytes.Buffer
	err = Receive(ctx, conn, &trace, nil, func(s Snapshot) error {
		if s.Accepted == 2 && s.Rejected == 3 && s.Fresh && s.Frame.Timestamp == 6 {
			seen = true
			cancel()
		}
		return nil
	})
	if trace.Len() != 334+1034 || binary.LittleEndian.Uint16(trace.Bytes()[8:10]) != 324 ||
		!bytes.Equal(trace.Bytes()[10:334], dash(5)) || !bytes.Equal(trace.Bytes()[344:], extended) {
		t.Fatal("invalid capture")
	}
	if err != nil || !seen {
		t.Fatal(err, seen)
	}
}

func TestUDPUpdatesDuringHIDWrite(t *testing.T) {
	conn, err := Listen(0)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	sender, err := net.DialUDP("udp4", nil, conn.LocalAddr().(*net.UDPAddr))
	if err != nil {
		t.Fatal(err)
	}
	defer sender.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	writing := make(chan struct{})
	release := make(chan struct{})
	updates := make(chan Frame, 3)
	nextTick := make(chan Snapshot, 1)
	done := make(chan error, 1)
	go func() {
		first := true
		update := func(f Frame, _ time.Duration) { updates <- f }
		done <- ReceiveWithOutput(ctx, conn, nil, update, func(s Snapshot) func() error {
			if first {
				first = false
				return func() error {
					close(writing)
					select {
					case <-ctx.Done():
					case <-release:
					}
					return nil
				}
			}
			nextTick <- s
			cancel()
			return nil
		})
	}()
	select {
	case <-writing:
	case <-ctx.Done():
		t.Fatal("motor did not start")
	}
	for i, racing := range []byte{1, 0, 1} {
		packet := dash(uint32(i + 1))
		packet[0] = racing
		if _, err := sender.Write(packet); err != nil {
			t.Fatal(err)
		}
		select {
		case frame := <-updates:
			if frame.Timestamp != uint32(i+1) || frame.Race != (racing == 1) {
				t.Fatal("out-of-order drive/menu transition", frame)
			}
		case <-ctx.Done():
			t.Fatal("HID write stalled telemetry")
		}
	}
	close(release)
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	select {
	case s := <-nextTick:
		if s.Accepted != 3 || !s.Frame.Race || s.Frame.Timestamp != 3 {
			t.Fatal(s)
		}
	default:
		t.Fatal("next motor tick did not see the latest frame")
	}
	// Cancellation joined the idle reader. Its previous socket can be reused.
	if _, err := sender.Write([]byte{77}); err != nil {
		t.Fatal(err)
	}
	if err := conn.SetReadDeadline(time.Now().Add(time.Second)); err != nil {
		t.Fatal(err)
	}
	var reply [1]byte
	if _, _, err := conn.ReadFromUDP(reply[:]); err != nil || reply[0] != 77 {
		t.Fatalf("socket after cancellation: %v, %v", reply, err)
	}
}

func motorSettings() map[string]any {
	settings := map[string]any{
		"enable_rpm_haptics": true, "rpm_gain_scale": 1.0,
		"enable_wheel_lock": true, "wheel_lock_rotation_threshold": 1.0,
		"abs_min_speed_kmh": 10.0, "abs_slip_ratio_threshold": 1.0,
		"abs_combined_slip_threshold": 1.0, "wheel_lock_gain_scale": 1.0,
		"grip_master_gain": 1.0, "enable_grip_immersive_beta": true, "enable_grip_engine_bed": true,
	}
	for i := 1; i <= 5; i++ {
		settings[fmt.Sprintf("grip_engine_curve_x%d", i)] = float64(i-1) / 4
		settings[fmt.Sprintf("grip_engine_curve_y%d", i)] = float64(i-1) * 25
	}
	return settings
}

func TestMotorLayers(t *testing.T) {
	settings := motorSettings()
	m := Frame{Race: true, SpeedKMH: 100, RPMRatio: .7, Brake: 255, Cylinders: 6, Rotation: [4]float32{50, 50, 50, 50}}
	lock, err := NewWheelLock(settings)
	if err != nil {
		t.Fatal(err)
	}
	lock.Update(m)
	if lock.Tick().peak() != 0 {
		t.Fatal("equal wheel speed and no slip should be quiet")
	}
	m.Rotation[0] = 0
	lock.Update(m)
	if lock.Tick().peak() < 2 {
		t.Fatal("missing wheel lock")
	}
	m.Brake = 0
	lock.Update(m)
	if lock.Tick().peak() == 0 {
		t.Fatal("abrupt release")
	}
	for range 8 {
		lock.Tick()
	}
	if lock.Tick().peak() != 0 {
		t.Fatal("wheel lock did not release")
	}
	r, err := NewRPM(settings)
	if err != nil {
		t.Fatal(err)
	}
	b, err := NewEngineBed(settings)
	if err != nil {
		t.Fatal(err)
	}
	if r.Tick(m, false).peak() < 2 || b.Tick(m).peak() < 2 {
		t.Fatal("missing engine output")
	}
	settings["enable_rpm_haptics"] = false
	r, err = NewRPM(settings)
	if err != nil || r.Tick(m, false).peak() != 0 {
		t.Fatal("disabled RPM", err)
	}
	settings["grip_engine_curve_x2"] = 0.
	if _, err := NewEngineBed(settings); err == nil {
		t.Fatal("duplicate curve position")
	}
}

// Settings shared by the standalone motor tests.
func mixerSettings() map[string]any {
	settings := motorSettings()
	for _, key := range []string{
		"enable_gear_shift", "enable_gear_shift_brake", "enable_wheelspin_buzz",
		"enable_rev_limiter", "enable_abs", "enable_slip_haptics", "enable_launch_spin_haptics",
		"enable_grip_abs_body", "enable_grip_wheel_lock_body",
		"enable_grip_shift_kick", "enable_grip_tire_slip_body", "enable_grip_tire_slip_body_output",
		"enable_grip_abs_body_output", "enable_grip_wheel_lock_body_output", "enable_grip_body_low_output",
		"enable_grip_wall_impact", "enable_grip_wall_impact_output", "enable_grip_puddle", "enable_grip_puddle_output",
		"enable_grip_rough_surface", "enable_grip_rough_surface_output",
	} {
		settings[key] = true
	}
	for _, key := range []string{
		"launch_spin_gain_scale", "slip_gain_scale", "shift_gain_scale", "redline_gain_scale",
		"abs_gain_scale", "grip_shift_gain", "grip_abs_body_gain", "grip_wheel_lock_body_gain", "grip_rough_surface_gain",
		"grip_tire_slip_body_gain", "grip_slip_body_threshold", "wheelspin_combined_slip_threshold",
		"launch_spin_combined_slip_threshold",
	} {
		settings[key] = 1.
	}
	for k, v := range map[string]float64{
		"grip_slip_body_min_speed_kmh": 10,
		"grip_event_hold_ms":           80, "grip_event_release_ms": 80,
		"grip_rough_light_threshold": .15, "grip_rough_heavy_threshold": .4,
		"gear_shift_duration_ms": 110, "redline_ratio": .95, "rev_limit_hold_ms": 80,
		"launch_spin_accel_threshold": 200, "launch_spin_speed_kmh": 15, "accel_deadzone": 20,
		"abs_brake_threshold": 80, "grip_rumble_strip_hold_ms": 80,
		"grip_puddle_gain": 1, "grip_puddle_depth_threshold": .1, "grip_body_event_min_speed_kmh": 2,
		"grip_wall_impact_gain": 1, "grip_wall_impact_min_speed_kmh": 20,
		"grip_wall_impact_speed_drop_kmh": 20, "grip_wall_impact_accel_threshold": 25,
		"grip_wall_impact_cooldown_ms": 500, "grip_collision_vel_threshold": 4,
		"grip_suspension_thud_delta_m": .1, "grip_suspension_hit_delta_per_s": 1,
		"grip_landing_impact_threshold": 10,
	} {
		settings[k] = v
	}
	for i := 1; i <= 5; i++ {
		settings[fmt.Sprintf("grip_slip_curve_x%d", i)] = float64(i - 1)
		settings[fmt.Sprintf("grip_slip_curve_y%d", i)] = float64(i-1) * 25
	}
	return settings
}

func TestMixer(t *testing.T) {
	settings := mixerSettings()
	bank := new(Samples)
	for i := range bank.ShiftSource {
		bank.ShiftSource[i] = byte(96 + 64*(i%4/2))
	}
	for i := range bank.Redline {
		bank.Redline[i] = byte(96 + 64*(i%2))
	}
	m, err := NewMixer(settings, bank)
	if err != nil {
		t.Fatal(err)
	}
	f := Frame{Race: true, Gear: 2, SpeedKMH: 90, Cylinders: 8, RPMRatio: .65, Accel: 150, Rotation: [4]float32{45, 45, 45, 45}}
	m.Update(f, 0)
	if out, on := m.Tick(); !on || out[0] != 0x9d {
		t.Fatal("missing RPM", out)
	}
	f.Surface[0] = .8
	m.Update(f, Period)
	for range 4 {
		m.Tick()
	}
	out, on := m.Tick()
	if !on || m.grips.playing != heavyRoad {
		t.Fatal("missing surface")
	}
	active := false
	for i := range 8 {
		active = active || out[2+3*i] != 128
		if out[3+3*i] != 128 {
			t.Fatal("surface on wrong side", out)
		}
	}
	if !active {
		t.Fatal("silent road", out)
	}
	f.Surface[0] = 0
	f.Gear++
	m.Update(f, 6*Period)
	for range 4 {
		out, _ = m.Tick()
	}
	if m.grips.playing != shiftKick || out[0] != 0x9d {
		t.Fatal("missing gear change", out)
	}
	for range 24 {
		m.Tick()
	}
	f.RPMRatio = 1
	m.Update(f, 34*Period)
	if out, _ = m.Tick(); out[1] != 64 || out[4] != 192 {
		t.Fatal("missing limiter", out)
	}
	f.RPMRatio = .4
	m.Update(f, 44*Period)
	if m.pedals.rev != nil {
		t.Fatal("limiter held too long")
	}
	if _, err := NewMixer(settings, nil); err == nil {
		t.Fatal("missing samples accepted")
	}
	delete(settings, "grip_rough_surface_gain")
	if _, err := NewMixer(settings, bank); err == nil {
		t.Fatal("incomplete profile accepted")
	}
}

// Receipt time drives the handoff even if no datagram arrived on a motor tick.
func TestMixerWaterTimesAndExpiry(t *testing.T) {
	m, err := NewMixer(mixerSettings(), new(Samples))
	if err != nil {
		t.Fatal(err)
	}
	frame := Frame{Race: true, Gear: 2, RPMRatio: .65, MaxRPM: 8000, Cylinders: 8,
		SpeedKMH: 90, Accel: 150, Puddle: [4]float32{0, 0, -.001, 0}}
	m.Update(frame, 0)
	if tick := m.Step(0, true); tick.Mode != Realtime || !tick.Send {
		t.Fatal("initial software setup", tick)
	}
	if tick := m.Step(80*time.Millisecond-1, true); tick.Mode != KeepMode {
		t.Fatal("early water handoff", tick)
	}
	if tick := m.Step(80*time.Millisecond, true); tick.Mode != NativeWater || tick.Send {
		t.Fatal("native water handoff", tick)
	}
	frame.Puddle = [4]float32{}
	m.Update(frame, 100*time.Millisecond)
	if tick := m.Step(350*time.Millisecond-1, true); tick.Mode != KeepMode || tick.Send {
		t.Fatal("early dry handoff", tick)
	}
	if tick := m.Step(350*time.Millisecond, true); tick.Mode != KeepMode || tick.Send {
		t.Fatal("dry reset tick", tick)
	}
	m.Update(frame, 354*time.Millisecond)
	if tick := m.Step(358*time.Millisecond, true); tick.Mode != Realtime || !tick.Send {
		t.Fatal("dry rearm", tick)
	}
	if tick := m.Step(854*time.Millisecond, true); !tick.Send {
		t.Fatal("expired at exactly 500 ms")
	}
	if tick := m.Step(854*time.Millisecond+1, true); tick.Mode != KeepMode || tick.Send {
		t.Fatal("expiry sent a report", tick)
	}
	m.Update(frame, time.Second)
	if tick := m.Step(time.Second, false); tick.Mode != Realtime || !tick.Send || tick.Payload[0]&0x18 != 0 {
		t.Fatal("trigger-only rearm", tick)
	}
}

func TestMotorClockAfterDelay(t *testing.T) {
	scheduled := time.Unix(42, 0)
	for _, c := range []struct{ delay, next time.Duration }{
		{0, Period}, {Period, Period}, {2 * Period, Period},
		{2*Period + 1, 3*Period + 1}, {5 * Period, 6 * Period},
	} {
		got := nextMotorTick(scheduled, scheduled.Add(c.delay)).Sub(scheduled)
		if got != c.next {
			t.Errorf("delay %v: next tick at %v, want %v", c.delay, got, c.next)
		}
	}
}
