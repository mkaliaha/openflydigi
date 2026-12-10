// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"encoding/json"
	"math"
	"os"
	"path/filepath"
	"testing"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

func writeGameFile(t *testing.T, path string, value any) {
	t.Helper()
	data, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	if err = os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(path, data, 0600); err != nil {
		t.Fatal(err)
	}
}

func gameFixture(t *testing.T) *gameProfile {
	t.Helper()
	root := t.TempDir()
	path := filepath.Join(root, "game_profiles", "synthetic.json")
	const config = `{"schemaVersion":3,"enabled":false,
 "grip":{"mix":{"grip":{"profile":"grip_dsp/a","enabled":true,"gain":0.41},
 "fusion":{"profile":"fusion_dsp/fast","enabled":true,"gain":0.63},"handoverMs":11}},
 "trigger":{"mix":{"trigger":{"profile":"trigger_dsp/b","enabled":true,"gain":0.75},
 "fusion":{"profile":"fusion_dsp/slow","enabled":true,"gain":0.25,"leftWeight":0.1,"rightWeight":0.9},"handoverMs":33}},
 "runtime":{"triggerMixFullPct":20,"triggerMixCurve":1,"triggerDuckGripPct":37},
 "voiceVad":{"enabled":true,"profile":"voice_vad/demo"}}`
	writeGameFile(t, path, json.RawMessage(config))
	g, err := loadGame(path, "")
	if err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"grip_dsp/a", "trigger_dsp/b"} {
		writeGameFile(t, filepath.Join(g.dir, name+".json"), testProfile())
	}
	c := testFusionConfig()
	writeGameFile(t, filepath.Join(g.dir, "fusion_dsp/fast.json"), c)
	c.WindowDelayMs = 20
	writeGameFile(t, filepath.Join(g.dir, "fusion_dsp/slow.json"), c)
	return g
}

func TestGameMixIndependentSources(t *testing.T) {
	g := gameFixture(t)
	mix, trigger, err := g.motors(false, "auto")
	if err != nil {
		t.Fatal(err)
	}
	p := testProfile()
	cfg := testFusionConfig()
	gripRef, err := xhaptics.NewFusionGrip(p, cfg, .41, .63, 11)
	if err != nil {
		t.Fatal(err)
	}
	cfg.WindowDelayMs = 20
	triggerRef, err := xhaptics.NewTriggerOnlyFusion(nil, cfg)
	if err != nil {
		t.Fatal(err)
	}
	tr, err := xhaptics.NewFusionTrigger(xhaptics.TriggerProfile{HPSS: p.HPSS, Mapper: p.Mapper}, xhaptics.TriggerMix{
		AudioGain: .75, FusionGain: .25, LeftWeight: .1, RightWeight: .9, HandoverMs: 33,
	})
	if err != nil {
		t.Fatal(err)
	}
	var input [2]xhaptics.Hop
	for i := range input[0] {
		input[0][i] = .25 * math.Sin(float64(i)*.19)
	}
	input[1] = input[0]
	for run := range 2 {
		mix.Reset()
		trigger.Reset()
		gripRef.Reset()
		triggerRef.Reset()
		tr.Reset()
		for i := range uint64(40) {
			r := xhaptics.RumbleSnapshot{Left: 60000, Right: 18000, Fresh: i >= 4 && i < 11, Checksum: true}
			a, b, on := mix.ProcessMotors(i, &input, r, trigger)
			wantA, active := gripRef.ProcessMotor(i, &input, r)
			_, wantB, _ := triggerRef.ProcessMotors(i, &input, r, tr)
			if a != wantA || on != active || b != wantB {
				t.Fatalf("run %d hop %d: profile mix differs from independent engines", run, i)
			}
		}
	}
}

func TestGameSourceSelection(t *testing.T) {
	g := gameFixture(t)
	g.Grip.Mix.Grip.Profile = "grip_dsp/missing"
	if _, _, err := g.motors(true, "auto"); err != nil {
		t.Fatal(err)
	}
	g.Grip.Mix.Grip.Enabled = false
	g.Trigger.Mix.Fusion.Enabled = false
	g.Trigger.Mix.Fusion.Profile = "fusion_dsp/missing"
	m, tr, err := g.motors(false, "auto")
	if err != nil {
		t.Fatal(err)
	}
	var input [2]xhaptics.Hop
	for i := range input[0] {
		input[0][i] = .5 * math.Sin(.2*float64(i))
	}
	input[1] = input[0]
	var grips xhaptics.GripMotorBlock
	var triggers xhaptics.TriggerMotorBlock
	for i := range uint64(5) {
		grips, triggers, _ = m.ProcessMotors(i, &input, xhaptics.RumbleSnapshot{}, tr)
	}
	if grips.Samples != ([11]xhaptics.GripMotorFrame{}) || triggers.Samples == ([11]float32{}) || triggers.Count != grips.Count {
		t.Fatal("disabled sources leaked or clocks diverged")
	}
	g.Trigger.Mix.Trigger.Enabled = false
	if _, _, err = g.motors(false, ""); err != nil {
		t.Fatal(err)
	}
	if _, _, err = g.motors(false, "auto"); err == nil {
		t.Fatal("accepted a requested pair without any source")
	}
	g.Trigger.Mix.Fusion = g.Grip.Mix.Fusion
	g.Trigger.Mix.Fusion.LeftWeight, g.Trigger.Mix.Fusion.RightWeight = new(float32), new(float32)
	*g.Trigger.Mix.Fusion.LeftWeight = 1
	m, tr, err = g.motors(false, "auto")
	if err != nil {
		t.Fatal(err)
	}
	for i := range uint64(4) {
		grips, triggers, _ = m.ProcessMotors(i, &input, xhaptics.RumbleSnapshot{Left: 65535, Fresh: true, Checksum: true}, tr)
	}
	if grips.Count != triggers.Count || triggers.Samples == ([11]float32{}) || grips.Samples == ([11]xhaptics.GripMotorFrame{}) {
		t.Fatal("missing Fusion-only outputs")
	}
}

func TestGameValidationAndOverrides(t *testing.T) {
	g := gameFixture(t)
	for _, ref := range []string{"", "trigger_dsp/b", "grip_dsp/../grip_dsp/a", "grip_dsp/.", "grip_dsp//a", "grip_dsp/a/b"} {
		g.Grip.Mix.Grip.Profile = ref
		if _, _, err := g.motors(false, ""); err == nil {
			t.Fatalf("accepted reference %q", ref)
		}
	}
	g.Grip.Mix.Grip.Profile = "grip_dsp/a"
	g.DSP = map[string]json.RawMessage{"grip_dsp": json.RawMessage(`{"HPSS":{"MaskFloor":0.5},"Mapper":{"Bands":[{"LowHz":77}]}}`)}
	var p xhaptics.GripProfile
	if err := g.module("grip_dsp", g.Grip.Mix.Grip.Profile, "", &p); err != nil {
		t.Fatal(err)
	}
	if p.HPSS.MaskFloor != .5 || p.HPSS.AnalysisHighHz != 6000 || len(p.Mapper.Bands) != 1 || p.Mapper.Bands[0] != (xhaptics.MapperBand{LowHz: 77}) {
		t.Fatalf("incorrect nested override: %+v", p)
	}
	g.DSP = nil
	g.Grip.Mix.Fusion.Gain = nil
	if _, _, err := g.motors(false, ""); err == nil {
		t.Fatal("accepted missing gain")
	}
	path := filepath.Join(t.TempDir(), "custom.json")
	writeGameFile(t, path, map[string]int{"schemaVersion": 4})
	if _, err := loadGame(path, g.dir); err == nil {
		t.Fatal("accepted unknown schema")
	}
	writeGameFile(t, path, map[string]int{"schemaVersion": 2})
	if custom, err := loadGame(path, g.dir); err != nil || custom.dir != g.dir {
		t.Fatalf("standalone profile: %v", err)
	}
}

func TestUserSettingsLayers(t *testing.T) {
	loader := testLoader(t)
	dir := t.TempDir()
	global, local := filepath.Join(dir, "global.json"), filepath.Join(dir, "game.json")
	loader.settings = []string{global, local}
	original, err := loader.load()
	if err != nil || original.files.changed() {
		t.Fatalf("missing optional files: %v", err)
	}
	writeGameFile(t, global, json.RawMessage(`{"version":1,"settings":{"runtime":{"triggerDuckGripPct":10},"grip":{"mix":{"grip":{"gain":0.65}}},"voiceVad":{"enabled":false}}}`))
	if !original.files.changed() {
		t.Fatal("missed first save")
	}
	writeGameFile(t, local, json.RawMessage(`{"version":1,"name":"Custom","settings":{"grip":{"mix":{"grip":{"gain":0},"fusion":{"enabled":false}}}}}`))
	game, err := loadGame(loader.path, "", loader.settings...)
	if err != nil {
		t.Fatal(err)
	}
	grip := game.Grip.Mix
	if *grip.Grip.Gain != 0 || grip.Grip.Profile != "grip_dsp/a" || !grip.Grip.Enabled || grip.Fusion.Enabled ||
		game.Runtime.TriggerDuckGripPct != 10 || game.Runtime.TriggerMixFullPct != 20 || game.VoiceVad.Enabled {
		t.Fatalf("sparse layers lost fields: %+v", game)
	}
	active, err := loader.load()
	if err != nil || active.files.changed() {
		t.Fatalf("active settings: %v", err)
	}
	for _, bad := range []string{
		`{"version":2,"settings":{}}`,
		`{"version":1,"settings":{"id":12}}`,
		`{"version":1,"settings":{"runtime":{"unknown":true}}}`,
		`{"version":1,"settings":{"trigger":{"mix":{"handoverMs":-5}}}}`,
	} {
		writeGameFile(t, local, json.RawMessage(bad))
		if _, err := loader.load(); err == nil {
			t.Fatalf("accepted %s", bad)
		}
	}
	writeGameFile(t, local, json.RawMessage(`{"version":1,"settings":{}}`))
	game, err = loadGame(loader.path, "", loader.settings...)
	if !active.files.changed() || err != nil || *game.Grip.Mix.Grip.Gain != .65 || !game.Grip.Mix.Fusion.Enabled {
		t.Fatalf("reset failed: %v", err)
	}
}
