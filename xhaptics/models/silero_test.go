// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

//go:build silero

package models

import (
	"testing"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

func TestSileroState(t *testing.T) {
	d, err := Open()
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := d.Close(); err != nil {
			t.Error(err)
		}
	}()
	var w xhaptics.VoiceWindow
	score := func() float32 {
		p, err := d.Score(&w)
		if err != nil || !(p >= 0 && p < .1) {
			t.Fatalf("silence score %g, error %v", p, err)
		}
		return p
	}
	first := score()
	if score() == first {
		t.Fatal("state did not advance")
	}
	d.Reset()
	if score() != first {
		t.Fatal("reset failed to reproduce first score")
	}
}
