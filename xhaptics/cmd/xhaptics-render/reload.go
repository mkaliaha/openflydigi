// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"fmt"
	"io"
	"time"

	"github.com/mkaliaha/openflydigi/xhaptics"
	"github.com/mkaliaha/openflydigi/xhaptics/models"
)

// Session options stay fixed, including the output format and motor pairs.
// Only the loader goroutine reads files or initializes the ONNX session.
type gameLoader struct {
	settings                          []string
	path, dir, triggerPath, voicePath string
	noGrips, noVoice, live            bool
	left, right                       int
	channels                          xhaptics.MotorChannels
	log                               io.Writer
	filter                            *xhaptics.VoiceFilter
	warned                            bool
}

type gameSettings struct {
	files   profileFiles
	preview *pressurePreview
	mix     *xhaptics.FusionGrip
	trigger *xhaptics.FusionTrigger
	filter  *xhaptics.VoiceFilter
	voice   xhaptics.VoiceProfile
}

func (l *gameLoader) load() (*gameSettings, error) {
	game, err := loadGame(l.path, l.dir, l.settings...)
	if err != nil {
		return nil, err
	}
	s := &gameSettings{files: game.files}
	s.preview, err = game.preview(l.left, l.right, l.channels)
	if err != nil {
		return nil, err
	}
	s.mix, s.trigger, err = game.motors(l.noGrips, l.triggerPath)
	if err != nil {
		return nil, err
	}
	if l.voicePath != "" {
		err = game.files.preset(l.voicePath, &s.voice)
	} else if l.noVoice || !game.VoiceVad.Enabled {
		return s, nil
	} else if !models.Available {
		if !l.warned {
			fmt.Fprintln(l.log, "Voice filtering unavailable in this build. Continuing without it. Build with make -C xhaptics voice to enable it.")
			l.warned = true
		}
		return s, nil
	} else {
		err = game.module("voice_vad", game.VoiceVad.Profile, "", &s.voice)
	}
	if err != nil {
		return nil, err
	}
	if err = s.voice.Validate(); err != nil {
		return nil, err
	}
	// A single detector owns the process-wide runtime until playback stops.
	// Once published, only the audio consumer mutates the filter.
	if l.filter == nil {
		l.filter, err = openVoice(s.voice, l.live)
		if err != nil {
			return nil, err
		}
	}
	s.filter = l.filter
	return s, nil
}

func (s *gameSettings) apply(grip *liveGrip, preview *pressurePreview) error {
	if s.filter != nil {
		if err := s.filter.SetProfile(s.voice); err != nil {
			return err
		}
		if grip.voice == nil {
			s.filter.Reset()
		}
	}
	grip.voice, grip.fusion, grip.trigger = s.filter, s.mix, s.trigger
	// Keep the live controller reader, pressure and release timestamp.
	preview.router = s.preview.router
	return nil
}

// An unbuffered handoff lets a newer edit supersede pending work while capture
// is paused. Failed edits leave the running processors untouched.
func (l *gameLoader) watch(ctx context.Context, files profileFiles, ticks <-chan time.Time, updates chan<- *gameSettings) {
	defer close(updates)
	var pending *gameSettings
	var send chan<- *gameSettings
	var lastError string
	for {
		select {
		case <-ctx.Done():
			return
		case send <- pending:
			files = pending.files
			pending, send = nil, nil
			fmt.Fprintln(l.log, "Reloaded xHaptics game profile", l.path)
		case <-ticks:
			if pending != nil && !pending.files.changed() {
				continue
			}
			pending, send = nil, nil
			if !files.changed() {
				lastError = ""
				continue
			}
			next, err := l.load()
			if err != nil {
				if err.Error() != lastError {
					fmt.Fprintln(l.log, "Keeping current xHaptics profile. Reload failed:", err)
					lastError = err.Error()
				}
				continue
			}
			if next.files.changed() {
				continue
			}
			lastError = ""
			pending, send = next, updates
		}
	}
}
