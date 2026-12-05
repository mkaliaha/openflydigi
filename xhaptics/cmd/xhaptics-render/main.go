// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

// Command xhaptics-render converts 48 kHz stereo PCM from stdin or PipeWire into
// 1 kHz stereo f32le grip samples on stdout using one HPSS preset.
package main

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"math"
	"os"
	"os/signal"
	"strconv"
	"sync/atomic"
	"syscall"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

func main() {
	list := flag.Bool("list", false, "list PipeWire playback stream serials and exit")
	stream := flag.String("stream", "", "capture this PipeWire playback serial instead of stdin")
	duration := flag.Duration("duration", 0, "live capture time limit (e.g. 10s, default until interrupted)")
	floatPCM := flag.Bool("f32", false, "read stereo f32le instead of s16le from stdin")
	profilePath := flag.String("profile", "", "path to a stereo grip HPSS preset JSON file")
	gainPath := flag.String("auto-gain", "", "optional auto_gain preset JSON for stereo input normalization")
	routingPath := flag.String("routing-profile", "", "game profile JSON supplying the optional runtime pressure settings")
	dynamic := flag.Bool("pressure-stdin", false, "read live LT/RT byte pairs from stdin with -stream and -routing-profile")
	left := flag.Int("lt", 0, "held left trigger pressure (0–255) for the routing preview")
	right := flag.Int("rt", 0, "held right trigger pressure (0–255) for the routing preview")
	flag.Usage = func() {
		fmt.Fprintln(os.Stderr, "Usage: xhaptics-render -profile FILE [options] < stereo-48000.s16le > grips-1000.f32le")
		fmt.Fprintln(os.Stderr, "       xhaptics-render -list")
		fmt.Fprintln(os.Stderr, "       xhaptics-render -profile FILE -stream SERIAL [-duration 10s] > grips-1000.f32le")
		flag.PrintDefaults()
	}
	flag.Parse()
	if *list && flag.NFlag() == 1 && flag.NArg() == 0 {
		if err := listStreams(os.Stdout); err != nil {
			fail(err)
		}
		return
	}
	serial, parseErr := strconv.ParseUint(*stream, 10, 64)
	invalidLive := *stream != "" && (parseErr != nil || serial == 0 || *floatPCM)
	if *list || *profilePath == "" || flag.NArg() != 0 || invalidLive || *duration < 0 || (*stream == "" && *duration != 0) {
		flag.Usage()
		os.Exit(2)
	}
	grip, err := loadGrip(*profilePath, *gainPath)
	if err != nil {
		fail(err)
	}
	preview, err := loadPressurePreview(*routingPath, *left, *right)
	if err != nil {
		fail(err)
	}
	if *dynamic {
		if serial == 0 || preview == nil || *left != 0 || *right != 0 {
			fail(fmt.Errorf("-pressure-stdin needs -stream and -routing-profile without fixed pressure"))
		}
		preview.pressure = new(atomic.Uint32)
		go readPressure(os.Stdin, preview.pressure)
	}
	if serial == 0 {
		err = render(grip, os.Stdin, os.Stdout, preview, *floatPCM)
	} else {
		ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
		err = capture(ctx, serial, *duration, grip, preview, os.Stdout)
		stop()
	}
	if err != nil {
		fail(err)
	}
}

func fail(err error) {
	fmt.Fprintln(os.Stderr, "xhaptics-render:", err)
	os.Exit(1)
}

func loadGrip(profilePath, gainPath string) (*xhaptics.StereoGrip, error) {
	data, err := os.ReadFile(profilePath)
	if err != nil {
		return nil, err
	}
	var profile xhaptics.GripProfile
	if err := json.Unmarshal(data, &profile); err != nil {
		return nil, fmt.Errorf("decode profile %s: %w", profilePath, err)
	}
	if gainPath != "" {
		data, err := os.ReadFile(gainPath)
		if err != nil {
			return nil, err
		}
		profile.AutoGain = new(xhaptics.AutoGainConfig)
		if err := json.Unmarshal(data, profile.AutoGain); err != nil {
			return nil, fmt.Errorf("decode auto-gain profile %s: %w", gainPath, err)
		}
	}
	grip, err := xhaptics.NewStereoGrip(profile)
	if err != nil {
		return nil, fmt.Errorf("load profile %s: %w", profilePath, err)
	}
	return grip, nil
}

func render(grip *xhaptics.StereoGrip, src io.Reader, dst io.Writer, preview *pressurePreview, floatPCM bool) error {
	const audioFramesPerTick = xhaptics.SampleRate / xhaptics.MotorSampleRate
	frameSize := 4
	if floatPCM {
		frameSize = 8
	}
	raw := make([]byte, xhaptics.HopSize*frameSize)
	var limiter xhaptics.DefaultGripLimiter
	var inputFrames, writtenFrames, seq uint64
	for {
		n, err := io.ReadFull(src, raw[:])
		if err != nil && err != io.EOF && err != io.ErrUnexpectedEOF {
			return err
		}
		if n%frameSize != 0 {
			return fmt.Errorf("incomplete stereo PCM frame at end of input")
		}
		if n == 0 && seq == 0 {
			return nil
		}
		input := decodePCM(raw[:n], floatPCM)
		block := grip.ProcessMotor(seq, &input)
		inputFrames += uint64(n / frameSize)
		frames := block.Samples[:block.Count]
		if n == 0 {
			// A zero hop reconstructs the last input hop. Keep the startup
			// delay and discard ticks belonging only to end padding.
			totalTicks := (xhaptics.HopSize + inputFrames) / audioFramesPerTick
			frames = frames[:totalTicks-writtenFrames]
		}
		shape(&limiter, preview, block.Valid, frames, writtenFrames)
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

func shape(limiter *xhaptics.DefaultGripLimiter, preview *pressurePreview, valid bool, frames []xhaptics.GripMotorFrame, writtenFrames uint64) {
	limiter.Apply(frames)
	if preview != nil && valid {
		if preview.pressure != nil {
			pair := preview.pressure.Load()
			preview.input.LeftPressure, preview.input.RightPressure = uint8(pair), uint8(pair>>8)
		}
		for i, frame := range frames {
			// Simulate a continuously active controller. Its first tick is 1 ms.
			preview.input.NowMs = writtenFrames + uint64(i) + 1
			preview.input.LastActivityMs = preview.input.NowMs
			frames[i] = preview.router.Route(0, frame, preview.input).Grips
		}
	}
}

func decodePCM(raw []byte, floatPCM bool) (input [2]xhaptics.Hop) {
	if floatPCM {
		for i := range len(raw) / 8 {
			for side := range 2 {
				v := float64(math.Float32frombits(binary.LittleEndian.Uint32(raw[8*i+4*side:])))
				if !math.IsNaN(v) && !math.IsInf(v, 0) {
					input[side][i] = v
				}
			}
		}
	} else {
		for i := range len(raw) / 4 {
			input[0][i] = float64(int16(binary.LittleEndian.Uint16(raw[i*4:]))) / 32768
			input[1][i] = float64(int16(binary.LittleEndian.Uint16(raw[i*4+2:]))) / 32768
		}
	}
	return
}
