// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

//go:build silero

// Package models owns the optional ONNX Runtime session for one renderer.
package models

import (
	_ "embed"
	"errors"
	"fmt"
	"os"
	"path/filepath"

	"github.com/mkaliaha/openflydigi/xhaptics"
	ort "github.com/yalue/onnxruntime_go"
)

const Available = true

// Native packages set the path of their distribution's versioned SONAME at link time.
var systemLibrary = "libonnxruntime.so.1"

//go:embed silero_vad.onnx
var model []byte

type detector struct {
	session                   *ort.AdvancedSession
	input, state, score, next *ort.Tensor[float32]
	rate                      *ort.Scalar[int64]
}

func libraryPath() string {
	if lib := os.Getenv("ONNXRUNTIME_LIB"); lib != "" {
		return lib
	}
	if executable, err := os.Executable(); err == nil {
		local := filepath.Join(filepath.Dir(executable), "libonnxruntime.so.1")
		if info, err := os.Stat(local); err == nil && info.Mode().IsRegular() {
			return local
		}
	}
	return systemLibrary
}

// UnavailableReason recognizes an absent optional package before reading voice presets.
// A present but incompatible library still reports its initialization error.
func UnavailableReason() string {
	lib := libraryPath()
	if filepath.IsAbs(lib) {
		if _, err := os.Stat(lib); os.IsNotExist(err) {
			return fmt.Sprintf("ONNX Runtime is missing at %s. Install the optional ONNX Runtime package or set ONNXRUNTIME_LIB.", lib)
		}
	}
	return ""
}

// Open initializes the process-wide runtime and binds reusable CPU tensors.
func Open() (xhaptics.VoiceDetector, error) {
	if reason := UnavailableReason(); reason != "" {
		return nil, errors.New(reason)
	}
	lib := libraryPath()
	ort.SetSharedLibraryPath(lib)
	if err := ort.InitializeEnvironment(); err != nil {
		return nil, fmt.Errorf("load ONNX Runtime from %q (override with ONNXRUNTIME_LIB): %w", lib, err)
	}
	d := new(detector)
	if err := d.init(); err != nil {
		d.Close()
		return nil, fmt.Errorf("initialize Silero: %w", err)
	}
	return d, nil
}

func (d *detector) init() error {
	if err := ort.DisableTelemetry(); err != nil {
		return err
	}
	opts, err := ort.NewSessionOptions()
	if err != nil {
		return err
	}
	defer opts.Destroy()
	if err = opts.SetIntraOpNumThreads(1); err != nil {
		return err
	}
	if err = opts.SetInterOpNumThreads(1); err != nil {
		return err
	}
	d.input, err = ort.NewEmptyTensor[float32](ort.NewShape(1, 576))
	if err != nil {
		return err
	}
	d.state, err = ort.NewEmptyTensor[float32](ort.NewShape(2, 1, 128))
	if err != nil {
		return err
	}
	d.rate, err = ort.NewScalar[int64](16000)
	if err != nil {
		return err
	}
	d.score, err = ort.NewEmptyTensor[float32](ort.NewShape(1, 1))
	if err != nil {
		return err
	}
	d.next, err = ort.NewEmptyTensor[float32](ort.NewShape(2, 1, 128))
	if err != nil {
		return err
	}
	d.session, err = ort.NewAdvancedSessionWithONNXData(model, []string{"input", "state", "sr"}, []string{"output", "stateN"},
		[]ort.Value{d.input, d.state, d.rate}, []ort.Value{d.score, d.next}, opts)
	return err
}

func (d *detector) Reset() { clear(d.state.GetData()) }

func (d *detector) Score(w *xhaptics.VoiceWindow) (float32, error) {
	copy(d.input.GetData(), w[:])
	if err := d.session.Run(); err != nil {
		return 0, fmt.Errorf("Silero inference: %w", err)
	}
	copy(d.state.GetData(), d.next.GetData())
	return d.score.GetData()[0], nil
}

func (d *detector) Close() error {
	var err error
	if d.session != nil {
		err = d.session.Destroy()
	}
	for _, t := range []*ort.Tensor[float32]{d.input, d.state, d.score, d.next} {
		if t != nil {
			err = errors.Join(err, t.Destroy())
		}
	}
	if d.rate != nil {
		err = errors.Join(err, d.rate.Destroy())
	}
	return errors.Join(err, ort.DestroyEnvironment())
}
