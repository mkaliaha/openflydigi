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
	for _, d := range [][]byte{{1}, dash(5), dash(3)} {
		if _, err = send.Write(d); err != nil {
			t.Fatal(err)
		}
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	seen := false
	var trace bytes.Buffer
	err = Receive(ctx, conn, &trace, nil, func(s Snapshot) error {
		if s.Accepted == 1 && s.Rejected == 2 && s.Fresh && s.Frame.Timestamp == 5 {
			seen = true
			cancel()
		}
		return nil
	})
	if trace.Len() != 334 || binary.LittleEndian.Uint16(trace.Bytes()[8:10]) != 324 || !bytes.Equal(trace.Bytes()[10:], dash(5)) {
		t.Fatal("invalid capture")
	}
	if err != nil || !seen {
		t.Fatal(err, seen)
	}
}

func motorSettings() map[string]any {
	settings := map[string]any{
		"enable_rpm_haptics": true, "rpm_gain_scale": 1.0,
		"enable_wheel_lock": true, "wheel_lock_rotation_threshold": 1.0,
		"abs_min_speed_kmh": 10.0, "abs_slip_ratio_threshold": 1.0,
		"abs_combined_slip_threshold": 1.0, "wheel_lock_gain_scale": 1.0,
		"grip_engine_gain": 1.0,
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

// Exercise the whole output path without downloading a profile or samples.
func TestMixer(t *testing.T) {
	settings := motorSettings()
	for _, key := range []string{
		"enable_gear_shift", "enable_gear_shift_brake", "enable_wheelspin_buzz",
		"enable_rev_limiter", "enable_grip_abs_body", "enable_grip_wheel_lock_body",
	} {
		settings[key] = true
	}
	for _, key := range []string{
		"launch_spin_gain_scale", "slip_gain_scale", "shift_gain_scale", "redline_gain_scale",
		"grip_shift_gain", "grip_abs_body_gain", "grip_wheel_lock_body_gain", "grip_rough_surface_gain",
		"grip_tire_slip_body_gain", "grip_slip_body_threshold", "wheelspin_combined_slip_threshold",
		"launch_spin_combined_slip_threshold",
	} {
		settings[key] = 1.
	}
	for k, v := range map[string]float64{
		"grip_slip_body_min_speed_kmh": 10, "grip_event_hold_ms": 80,
		"grip_rough_light_threshold": .15, "grip_rough_heavy_threshold": .4,
		"gear_shift_duration_ms": 110, "redline_ratio": .95, "rev_limit_hold_ms": 80,
		"launch_spin_accel_threshold": 200, "launch_spin_speed_kmh": 15, "accel_deadzone": 20,
		"abs_brake_threshold": 80,
	} {
		settings[k] = v
	}
	for i := 1; i <= 5; i++ {
		settings[fmt.Sprintf("grip_slip_curve_x%d", i)] = float64(i - 1)
		settings[fmt.Sprintf("grip_slip_curve_y%d", i)] = float64(i-1) * 25
	}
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
