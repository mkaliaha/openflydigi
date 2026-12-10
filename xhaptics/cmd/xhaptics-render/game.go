// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

type source struct {
	Profile                       string
	Enabled                       bool
	Gain, LeftWeight, RightWeight *float32
}

type gameMix struct {
	Grip, Trigger, Fusion source
	HandoverMs            *float32
}

type gameProfile struct {
	SchemaVersion int
	Grip, Trigger struct{ Mix gameMix }
	AutoGain      struct {
		Profile string
		Enabled *bool
	}
	VoiceVad struct {
		Profile string
		Enabled bool
	}
	Runtime *xhaptics.MotorRoutingConfig
	DSP     map[string]json.RawMessage
	dir     string
	files   profileFiles
}

func readGame(path string) (*gameProfile, error) {
	files := make(profileFiles)
	data, err := files.read(path)
	if err != nil {
		return nil, err
	}
	var g gameProfile
	if err = json.Unmarshal(trimProfileCommas(data), &g); err != nil {
		return nil, fmt.Errorf("decode game profile %s: %w", path, err)
	}
	g.files = files
	g.dir = filepath.Join(filepath.Dir(path), "..", "dsp_profiles")
	return &g, nil
}

func loadGame(path, dir string, settings ...string) (*gameProfile, error) {
	g, err := readGame(path)
	if err != nil {
		return nil, err
	}
	if g.SchemaVersion != 2 && g.SchemaVersion != 3 {
		return nil, fmt.Errorf("unsupported game profile schema %d", g.SchemaVersion)
	}
	for _, file := range settings {
		if err := g.applySettings(file); err != nil {
			return nil, fmt.Errorf("settings %s: %w", file, err)
		}
	}
	if dir != "" {
		g.dir = dir
	}
	return g, nil
}

// User settings are sparse. Decode into the existing nested structs so a
// changed gain leaves its source, enable switch and other pairs intact.
func (g *gameProfile) applySettings(path string) error {
	data, err := g.files.read(path)
	if os.IsNotExist(err) {
		// Watch for the first edit even if the scope has never been saved.
		g.files[path] = [sha256.Size]byte{}
		return nil
	}
	if err != nil {
		return err
	}
	var layer struct {
		Version  int
		Settings map[string]json.RawMessage
	}
	if err := json.Unmarshal(data, &layer); err != nil {
		return err
	}
	if layer.Version != 1 || layer.Settings == nil {
		return fmt.Errorf("invalid settings or unsupported version")
	}
	for key, raw := range layer.Settings {
		var dest any
		switch key {
		case "grip":
			dest = &g.Grip
		case "trigger":
			dest = &g.Trigger
		case "autoGain":
			dest = &g.AutoGain
		case "voiceVad":
			dest = &g.VoiceVad
		case "runtime":
			dest = &g.Runtime
		default:
			return fmt.Errorf("unknown section %q", key)
		}
		decoder := json.NewDecoder(bytes.NewReader(raw))
		decoder.DisallowUnknownFields()
		if err := decoder.Decode(dest); err != nil {
			return err
		}
	}
	return nil
}

// References must name a single file in the correct module directory.
// Explicit command-line file overrides are independent of this namespace.
func (g *gameProfile) module(kind, ref, override string, dest any) error {
	path := override
	if path == "" {
		id, ok := strings.CutPrefix(ref, kind+"/")
		if !ok || !filepath.IsLocal(id) || filepath.Base(id) != id || id == "." || strings.Contains(id, "\\") {
			return fmt.Errorf("invalid %s preset reference %q", kind, ref)
		}
		path = filepath.Join(g.dir, kind, id+".json")
	}
	patch, ok := g.DSP[kind]
	if !ok {
		return g.files.preset(path, dest)
	}
	// Overlay nested objects but replace arrays, including every mapper band.
	// A second unmarshal into a populated slice would retain stale fields.
	var base, changes map[string]any
	if err := g.files.preset(path, &base); err != nil {
		return err
	}
	if err := json.Unmarshal(patch, &changes); err != nil || changes == nil || base == nil {
		return fmt.Errorf("dsp.%s and its preset must be objects", kind)
	}
	mergeObject(base, changes)
	data, err := json.Marshal(base)
	if err != nil {
		return err
	}
	if err = json.Unmarshal(data, dest); err != nil {
		return fmt.Errorf("decode overridden %s: %w", kind, err)
	}
	return nil
}

func mergeObject(base, changes map[string]any) {
	for key, value := range changes {
		old, oldObject := base[key].(map[string]any)
		next, newObject := value.(map[string]any)
		if oldObject && newObject {
			mergeObject(old, next)
		} else {
			base[key] = value
		}
	}
}

func (m gameMix) gains(kind string, audio source) (a, f, h float32, err error) {
	if !audio.Enabled && !m.Fusion.Enabled {
		return 0, 0, 0, fmt.Errorf("no enabled %s sources", kind)
	}
	if m.HandoverMs == nil || audio.Enabled && audio.Gain == nil || m.Fusion.Enabled && m.Fusion.Gain == nil {
		return 0, 0, 0, fmt.Errorf("%s mix needs gains for enabled sources and handoverMs", kind)
	}
	if audio.Enabled {
		a = *audio.Gain
	}
	if m.Fusion.Enabled {
		f = *m.Fusion.Gain
	}
	return a, f, *m.HandoverMs, nil
}

func (g *gameProfile) triggerMix(path string) (*xhaptics.FusionTrigger, error) {
	m := g.Trigger.Mix
	a, f, h, err := m.gains("trigger", m.Trigger)
	if err != nil {
		return nil, err
	}
	mix := xhaptics.TriggerMix{AudioGain: a, FusionGain: f, HandoverMs: h}
	if m.Fusion.Enabled {
		if m.Fusion.LeftWeight == nil || m.Fusion.RightWeight == nil {
			return nil, fmt.Errorf("trigger Fusion needs leftWeight and rightWeight")
		}
		mix.LeftWeight, mix.RightWeight = *m.Fusion.LeftWeight, *m.Fusion.RightWeight
	}
	var preset *xhaptics.TriggerProfile
	if path == "auto" {
		path = ""
	}
	if m.Trigger.Enabled {
		preset = new(xhaptics.TriggerProfile)
		if err = g.module("trigger_dsp", m.Trigger.Profile, path, preset); err != nil {
			return nil, err
		}
	} else if path != "" {
		return nil, fmt.Errorf("cannot override a disabled trigger audio source")
	}
	return xhaptics.NewTriggerMix(preset, mix)
}

// Resolve only requested motor pairs. A trigger-only pad must not depend on
// the presence or algorithm of a grip preset it will never use.
func (g *gameProfile) motors(noGrips bool, triggerPath string) (*xhaptics.FusionGrip, *xhaptics.FusionTrigger, error) {
	var m xhaptics.MotorMix
	var err error
	useGain := g.AutoGain.Profile != ""
	if g.AutoGain.Enabled != nil {
		useGain = *g.AutoGain.Enabled
	}
	if useGain {
		m.AutoGain = new(xhaptics.AutoGainConfig)
		if err = g.module("auto_gain", g.AutoGain.Profile, "", m.AutoGain); err != nil {
			return nil, nil, err
		}
	}
	// The same Fusion preset serves both pairs in the packaged default.
	// Resolve once and share its filter state. Distinct references get
	// independent envelopes and handover decisions.
	presets := make(map[string]*xhaptics.FusionConfig)
	fusion := func(s source) (*xhaptics.FusionConfig, error) {
		if !s.Enabled {
			return nil, nil
		}
		if cfg := presets[s.Profile]; cfg != nil {
			return cfg, nil
		}
		cfg := new(xhaptics.FusionConfig)
		if err := g.module("fusion_dsp", s.Profile, "", cfg); err != nil {
			return nil, err
		}
		presets[s.Profile] = cfg
		return cfg, nil
	}
	if !noGrips {
		grip := g.Grip.Mix
		m.AudioGain, m.FusionGain, m.HandoverMs, err = grip.gains("grip", grip.Grip)
		if err != nil {
			return nil, nil, err
		}
		if grip.Grip.Enabled {
			m.Grip = new(xhaptics.GripProfile)
			if err = g.module("grip_dsp", grip.Grip.Profile, "", m.Grip); err != nil {
				return nil, nil, err
			}
		}
		m.GripFusion, err = fusion(grip.Fusion)
		if err != nil {
			return nil, nil, err
		}
	}
	var trigger *xhaptics.FusionTrigger
	if triggerPath != "" {
		trigger, err = g.triggerMix(triggerPath)
		if err != nil {
			return nil, nil, err
		}
		m.TriggerFusion, err = fusion(g.Trigger.Mix.Fusion)
		if err != nil {
			return nil, nil, err
		}
	}
	motors, err := xhaptics.NewMotorMix(m)
	return motors, trigger, err
}

// Hash the exact bytes used for each module before trimming commas in place.
type profileFiles map[string][sha256.Size]byte

func (files profileFiles) read(path string) ([]byte, error) {
	data, err := os.ReadFile(path)
	if err == nil && files != nil {
		files[path] = sha256.Sum256(data)
	}
	return data, err
}

func (files profileFiles) changed() bool {
	for path, digest := range files {
		data, err := os.ReadFile(path)
		if os.IsNotExist(err) && digest == ([sha256.Size]byte{}) {
			continue
		}
		if err != nil || sha256.Sum256(data) != digest {
			return true
		}
	}
	return false
}

func readPreset(path string, dest any) error {
	return profileFiles(nil).preset(path, dest)
}

func (files profileFiles) preset(path string, dest any) error {
	data, err := files.read(path)
	if err != nil {
		return err
	}
	if err = json.Unmarshal(trimProfileCommas(data), dest); err != nil {
		return fmt.Errorf("decode preset %s: %w", path, err)
	}
	return nil
}
