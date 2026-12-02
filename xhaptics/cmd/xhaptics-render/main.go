// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

// Command xhaptics-render converts 48 kHz stereo s16le on stdin into
// 1 kHz stereo f32le grip samples on stdout using one HPSS preset.
package main

import (
	"encoding/binary"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"math"
	"os"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

func main() {
	profilePath := flag.String("profile", "", "path to a stereo grip HPSS preset JSON file")
	routingPath := flag.String("routing-profile", "", "game profile JSON supplying the optional runtime pressure settings")
	left := flag.Int("lt", 0, "held left trigger pressure (0–255) for the routing preview")
	right := flag.Int("rt", 0, "held right trigger pressure (0–255) for the routing preview")
	flag.Usage = func() {
		fmt.Fprintln(os.Stderr, "Usage: xhaptics-render -profile FILE [options] < stereo-48000.s16le > grips-1000.f32le")
		flag.PrintDefaults()
	}
	flag.Parse()
	if *profilePath == "" || flag.NArg() != 0 {
		flag.Usage()
		os.Exit(2)
	}
	if err := run(*profilePath, *routingPath, *left, *right); err != nil {
		fmt.Fprintln(os.Stderr, "xhaptics-render:", err)
		os.Exit(1)
	}
}

func run(profilePath, routingPath string, left, right int) error {
	data, err := os.ReadFile(profilePath)
	if err != nil {
		return err
	}
	var profile xhaptics.GripProfile
	if err := json.Unmarshal(data, &profile); err != nil {
		return fmt.Errorf("decode profile %s: %w", profilePath, err)
	}
	grip, err := xhaptics.NewStereoGrip(profile)
	if err != nil {
		return fmt.Errorf("load profile %s: %w", profilePath, err)
	}
	preview, err := loadPressurePreview(routingPath, left, right)
	if err != nil {
		return err
	}
	return render(grip, os.Stdin, os.Stdout, preview)
}

func render(grip *xhaptics.StereoGrip, src io.Reader, dst io.Writer, preview *pressurePreview) error {
	const audioFramesPerTick = xhaptics.SampleRate / xhaptics.MotorSampleRate
	var raw [xhaptics.HopSize * 4]byte
	var limiter xhaptics.DefaultGripLimiter
	var inputFrames, writtenFrames, seq uint64
	for {
		n, err := io.ReadFull(src, raw[:])
		if err != nil && err != io.EOF && err != io.ErrUnexpectedEOF {
			return err
		}
		if n%4 != 0 {
			return fmt.Errorf("incomplete stereo s16le frame at end of input")
		}
		if n == 0 && seq == 0 {
			return nil
		}
		var input [2]xhaptics.Hop
		for i := range n / 4 {
			input[0][i] = float64(int16(binary.LittleEndian.Uint16(raw[i*4:]))) / 32768
			input[1][i] = float64(int16(binary.LittleEndian.Uint16(raw[i*4+2:]))) / 32768
		}
		block := grip.ProcessMotor(seq, &input)
		inputFrames += uint64(n / 4)
		frames := block.Samples[:block.Count]
		if n == 0 {
			// A zero hop reconstructs the last input hop. Keep the startup
			// delay and discard ticks belonging only to end padding.
			totalTicks := (xhaptics.HopSize + inputFrames) / audioFramesPerTick
			frames = frames[:totalTicks-writtenFrames]
		}
		limiter.Apply(frames)
		if preview != nil && block.Valid {
			for i, frame := range frames {
				// Simulate a continuously active controller. Its first tick is 1 ms.
				preview.input.NowMs = writtenFrames + uint64(i) + 1
				preview.input.LastActivityMs = preview.input.NowMs
				frames[i] = preview.router.Route(0, frame, preview.input).Grips
			}
		}
		if err := writeFrames(dst, frames); err != nil {
			return err
		}
		if n == 0 {
			return nil
		}
		writtenFrames += uint64(len(frames))
		seq++
	}
}

func writeFrames(dst io.Writer, frames []xhaptics.GripMotorFrame) error {
	var raw [len(xhaptics.GripMotorBlock{}.Samples) * 8]byte
	for i, frame := range frames {
		binary.LittleEndian.PutUint32(raw[i*8:], math.Float32bits(frame.Left))
		binary.LittleEndian.PutUint32(raw[i*8+4:], math.Float32bits(frame.Right))
	}
	n, err := dst.Write(raw[:len(frames)*8])
	if err == nil && n != len(frames)*8 {
		return io.ErrShortWrite
	}
	return err
}
