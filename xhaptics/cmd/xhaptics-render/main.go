// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

// Command xhaptics-render converts 48 kHz stereo PCM from stdin or PipeWire into
// 1 kHz stereo f32le grip samples or routed eight-tick Fusion packets.
package main

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"math"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/mkaliaha/openflydigi/xhaptics"
	"github.com/mkaliaha/openflydigi/xhaptics/models"
)

func main() {
	list := flag.Bool("list", false, "list PipeWire playback stream serials and exit")
	stream := flag.String("stream", "", "PipeWire playback serial or silence for a timed Fusion test")
	fusionPath := flag.String("fusion", "", "Fusion preset for live grip mixing (requires -rumble-fd)")
	noGrips := flag.Bool("no-grips", false, "render trigger Fusion without linear grips")
	triggerPath := flag.String("trigger-profile", "", "trigger HPSS preset or auto for live Fusion (writes XH01 packets instead of stereo)")
	rumbleFD := flag.Int("rumble-fd", -1, "inherited nonblocking hidraw reader for -fusion")
	duration := flag.Duration("duration", 0, "live capture time limit (e.g. 10s, default until interrupted)")
	floatPCM := flag.Bool("f32", false, "read stereo f32le instead of s16le from stdin")
	profilePath := flag.String("profile", "", "path to a stereo grip HPSS preset JSON file")
	voicePath := flag.String("voice", "", "optional voice_vad preset JSON (requires the voice build and ONNX Runtime)")
	gainPath := flag.String("auto-gain", "", "optional auto_gain preset JSON for stereo input normalization")
	routingPath := flag.String("routing-profile", "", "game profile JSON supplying the optional runtime pressure settings")
	controls := flag.Bool("controls-stdin", false, "read LT/RT/activity triples for live grip Fusion and write XH01 packets")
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
	silence := *stream == "silence" && *fusionPath != "" && *duration > 0
	if (*fusionPath != "" && (*rumbleFD < 3 || *stream == "")) || (*fusionPath == "" && *rumbleFD != -1) {
		fail(fmt.Errorf("Fusion needs -fusion FILE, -rumble-fd FD and -stream SERIAL (or -stream silence -duration TIME)"))
	}
	invalidLive := *stream != "" && (!silence && (parseErr != nil || serial == 0) || *floatPCM)
	if *noGrips && *triggerPath == "" {
		fail(fmt.Errorf("-no-grips requires -trigger-profile"))
	}
	if (*triggerPath != "" || *controls) && *routingPath == "" && *fusionPath != "" {
		*routingPath = filepath.Join(filepath.Dir(*fusionPath), "..", "..", "game_profiles", "default.json")
	}
	if *noGrips {
		*profilePath = ""
	}
	if *list || (!*noGrips && *profilePath == "") || flag.NArg() != 0 || invalidLive || *duration < 0 || (*stream == "" && *duration != 0) {
		flag.Usage()
		os.Exit(2)
	}
	profile, err := loadProfile(*profilePath, *gainPath)
	if err != nil {
		fail(err)
	}
	var grip liveGrip
	if *fusionPath != "" {
		grip.fusion, err = loadFusion(profile, *fusionPath, *noGrips)
	} else {
		grip.audio, err = xhaptics.NewStereoGrip(profile)
	}
	if err != nil {
		fail(err)
	}
	// Standalone previews model trigger ducking even without trigger audio.
	channels := gripChannels | triggerChannels
	if *noGrips {
		channels = triggerChannels
	} else if *controls && *triggerPath == "" {
		channels = gripChannels
	}
	preview, err := loadPressurePreview(*routingPath, *left, *right, channels)
	if err != nil {
		fail(err)
	}
	if *triggerPath != "" {
		if grip.fusion == nil || preview == nil {
			fail(fmt.Errorf("-trigger-profile requires -fusion and -routing-profile"))
		}
		grip.trigger, err = loadTrigger(*triggerPath, *routingPath)
		if err != nil {
			fail(err)
		}
	}
	if *controls {
		if *noGrips || grip.fusion == nil || preview == nil || *dynamic || *left != 0 || *right != 0 {
			fail(fmt.Errorf("-controls-stdin needs live grip Fusion without other pressure options"))
		}
		preview.controls = new(liveControls)
		go preview.controls.read(os.Stdin)
	}
	if *dynamic {
		if *stream == "" || preview == nil || *left != 0 || *right != 0 {
			fail(fmt.Errorf("-pressure-stdin needs -stream and -routing-profile without fixed pressure"))
		}
		preview.pressure = new(atomic.Uint32)
		go readPressure(os.Stdin, preview.pressure)
	}
	if *voicePath != "" {
		grip.voice, err = loadVoice(*voicePath, *stream != "")
		if err != nil {
			fail(err)
		}
	}
	if *stream == "" {
		err = render(grip.audio, os.Stdin, os.Stdout, preview, *floatPCM, grip.voice)
	} else {
		ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
		err = grip.run(ctx, *rumbleFD, serial, *duration, preview, os.Stdout)
		stop()
	}
	if grip.voice != nil {
		err = errors.Join(err, grip.voice.Close())
		if *stream != "" {
			s := grip.voice.Stats()
			if *noGrips {
				s.GripHops = 0
			}
			if grip.trigger == nil {
				s.TriggerHops = 0
			}
			fmt.Fprintf(os.Stderr, "voice windows=%d missed=%d attenuated hops grip=%d trigger=%d\n", s.Submitted, s.Missed, s.GripHops, s.TriggerHops)
		}
	}
	if err != nil {
		fail(err)
	}
}

func fail(err error) {
	fmt.Fprintln(os.Stderr, "xhaptics-render:", err)
	os.Exit(1)
}

func loadVoice(path string, live bool) (*xhaptics.VoiceFilter, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var p xhaptics.VoiceProfile
	if err = json.Unmarshal(data, &p); err != nil {
		return nil, fmt.Errorf("decode voice profile %s: %w", path, err)
	}
	if err = p.Validate(); err != nil {
		return nil, err
	}
	d, err := models.Open()
	if err != nil {
		return nil, err
	}
	return xhaptics.NewVoiceFilter(p, d, live)
}

func loadProfile(profilePath, gainPath string) (xhaptics.GripProfile, error) {
	var profile xhaptics.GripProfile
	if profilePath != "" {
		data, err := os.ReadFile(profilePath)
		if err != nil {
			return profile, err
		}
		if err := json.Unmarshal(data, &profile); err != nil {
			return profile, fmt.Errorf("decode profile %s: %w", profilePath, err)
		}
	}
	if gainPath != "" {
		data, err := os.ReadFile(gainPath)
		if err != nil {
			return profile, err
		}
		profile.AutoGain = new(xhaptics.AutoGainConfig)
		if err := json.Unmarshal(data, profile.AutoGain); err != nil {
			return profile, fmt.Errorf("decode auto-gain profile %s: %w", gainPath, err)
		}
	}
	return profile, nil
}

func render(grip *xhaptics.StereoGrip, src io.Reader, dst io.Writer, preview *pressurePreview, floatPCM bool, voice *xhaptics.VoiceFilter) error {
	const audioFramesPerTick = xhaptics.SampleRate / xhaptics.MotorSampleRate
	frameSize := 4
	if floatPCM {
		frameSize = 8
	}
	raw := make([]byte, xhaptics.HopSize*frameSize)
	var limiter xhaptics.DefaultGripLimiter
	var inputFrames, writtenFrames, seq uint64
	gain := float32(1)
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
		if voice != nil && n != 0 {
			gains, err := voice.Process(&input)
			if err != nil {
				return err
			}
			gain = gains.Grip
		}
		block := grip.ProcessMotorWithGain(seq, &input, gain)
		inputFrames += uint64(n / frameSize)
		frames := block.Samples[:block.Count]
		if n == 0 {
			// A zero hop reconstructs the last input hop. Keep the startup
			// delay and discard ticks belonging only to end padding.
			totalTicks := (xhaptics.HopSize + inputFrames) / audioFramesPerTick
			frames = frames[:totalTicks-writtenFrames]
		}
		shape(&limiter, preview, block.Valid, frames, writtenFrames, nil)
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

type routedHop [len(xhaptics.GripMotorBlock{}.Samples)]xhaptics.RoutedMotorFrame

func shape(limiter *xhaptics.DefaultGripLimiter, preview *pressurePreview, valid bool,
	frames []xhaptics.GripMotorFrame, writtenFrames uint64, trigger *xhaptics.TriggerMotorBlock) (routed routedHop) {
	limiter.Apply(frames)
	if preview != nil && valid {
		if preview.controls != nil {
			preview.controls.snapshot(&preview.input, time.Now())
		} else if preview.pressure != nil {
			pair := preview.pressure.Load()
			preview.input.LeftPressure, preview.input.RightPressure = uint8(pair), uint8(pair>>8)
		}
		for i, frame := range frames {
			if preview.controls == nil {
				// Standalone previews assume continuous input.
				preview.input.NowMs = writtenFrames + uint64(i) + 1
				preview.input.LastActivityMs = preview.input.NowMs
			}
			var sample float32
			if trigger != nil {
				sample = trigger.Samples[i]
			}
			routed[i] = preview.router.Route(sample, frame, preview.input)
			frames[i] = routed[i].Grips
		}
	}
	return routed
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
