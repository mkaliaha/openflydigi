// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

// Command xhaptics-render converts 48 kHz stereo PCM from stdin or PipeWire into
// 1 kHz stereo f32le grip samples or routed eight-tick Fusion packets.
package main

import (
	"context"
	"encoding/binary"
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
	var events lifecycle
	err := run(os.Args[1:], &events)
	if status := events.finish(err); status != 0 {
		os.Exit(status)
	}
}

func run(args []string, events *lifecycle) error {
	if len(args) > 0 && args[0] == "forza-monitor" {
		events.start()
		return forzaMonitor(args[1:])
	}
	flags := flag.NewFlagSet("xhaptics-render", flag.ContinueOnError)
	checkVoice := flags.Bool("check-voice", false, "check speech filtering and ONNX Runtime, then exit")
	list := flags.Bool("list", false, "list PipeWire playback stream serials and exit")
	stream := flags.String("stream", "", "PipeWire playback serial or silence for a timed Fusion test")
	fusionPath := flags.String("fusion", "", "Fusion preset for live grip mixing (requires -rumble-fd)")
	noGrips := flags.Bool("no-grips", false, "render trigger Fusion without linear grips")
	triggerPath := flags.String("trigger-profile", "", "trigger HPSS preset or auto for live Fusion (writes XH01 packets instead of stereo)")
	rumbleFD := flags.Int("rumble-fd", -1, "inherited nonblocking hidraw reader for -fusion")
	duration := flags.Duration("duration", 0, "live capture time limit (e.g. 10s, default until interrupted)")
	floatPCM := flags.Bool("f32", false, "read stereo f32le instead of s16le from stdin")
	gamePath := flags.String("game-profile", "", "load the full game profile JSON and its DSP modules")
	dspDir := flags.String("dsp-dir", "", "module directory for a standalone -game-profile file")
	var settings []string
	flags.Func("settings", "optional user settings layer for -game-profile (repeat in priority order)", func(path string) error {
		if path == "" {
			return fmt.Errorf("missing settings path")
		}
		settings = append(settings, path)
		return nil
	})
	watch := flags.Bool("watch", false, "reload a live -game-profile and its presets on changes")
	noVoice := flags.Bool("no-voice", false, "ignore the game profile voice filter")
	profilePath := flags.String("profile", "", "path to a stereo grip HPSS preset JSON file")
	voicePath := flags.String("voice", "", "optional voice_vad preset JSON (requires the voice build and ONNX Runtime)")
	gainPath := flags.String("auto-gain", "", "optional auto_gain preset JSON for stereo input normalization")
	routingPath := flags.String("routing-profile", "", "game profile JSON supplying the optional runtime pressure settings")
	controls := flags.Bool("controls-stdin", false, "read LT/RT/activity triples for live grip Fusion and write XH01 packets")
	dynamic := flags.Bool("pressure-stdin", false, "read live LT/RT byte pairs from stdin with -stream and -routing-profile")
	left := flags.Int("lt", 0, "held left trigger pressure (0–255) for the routing preview")
	right := flags.Int("rt", 0, "held right trigger pressure (0–255) for the routing preview")
	flags.Usage = func() {
		fmt.Fprintln(os.Stderr, "Usage: xhaptics-render -profile FILE [options] < stereo-48000.s16le > grips-1000.f32le")
		fmt.Fprintln(os.Stderr, "       xhaptics-render -game-profile FILE [-no-voice] [options]")
		fmt.Fprintln(os.Stderr, "       xhaptics-render -list")
		fmt.Fprintln(os.Stderr, "       xhaptics-render forza-monitor [-port 5300] [-duration 10s]")
		fmt.Fprintln(os.Stderr, "       xhaptics-render -profile FILE -stream SERIAL [-duration 10s] > grips-1000.f32le")
		flags.PrintDefaults()
	}
	if err := flags.Parse(args); err != nil {
		if err == flag.ErrHelp {
			return err
		}
		events.start()
		return usageError{err}
	}
	if *checkVoice && flags.NFlag() == 1 && flags.NArg() == 0 {
		detector, err := models.Open()
		if err != nil {
			return err
		}
		return detector.Close()
	}
	if *list && flags.NFlag() == 1 && flags.NArg() == 0 {
		return listStreams(os.Stdout)
	}
	events.start()
	unified := *gamePath != ""
	if len(settings) != 0 && !unified {
		return fmt.Errorf("-settings requires -game-profile")
	}
	if *watch && (!unified || *stream == "") {
		return fmt.Errorf("-watch requires -game-profile and -stream")
	}
	if !unified && *dspDir != "" {
		return fmt.Errorf("-dsp-dir requires -game-profile")
	}
	if unified && (*profilePath != "" || *gainPath != "" || *fusionPath != "" || *routingPath != "") {
		return fmt.Errorf("-game-profile replaces -profile, -auto-gain, -fusion and -routing-profile")
	}
	if *noVoice && (!unified || *voicePath != "") {
		return fmt.Errorf("-no-voice needs -game-profile without -voice")
	}
	withRumble := *fusionPath != "" || (unified && *rumbleFD != -1)
	serial, parseErr := strconv.ParseUint(*stream, 10, 64)
	silence := *stream == "silence" && withRumble && *duration > 0
	if (withRumble && (*rumbleFD < 3 || *stream == "")) || (!withRumble && *rumbleFD != -1) {
		return fmt.Errorf("Fusion needs -fusion FILE or -game-profile FILE, -rumble-fd FD and -stream SERIAL (or -stream silence -duration TIME)")
	}
	invalidLive := *stream != "" && (!silence && (parseErr != nil || serial == 0) || *floatPCM)
	if *triggerPath != "" && !withRumble {
		return fmt.Errorf("-trigger-profile requires live Fusion with -rumble-fd")
	}
	if *noGrips && *triggerPath == "" {
		return fmt.Errorf("-no-grips requires -trigger-profile")
	}
	if (*triggerPath != "" || *controls) && *routingPath == "" && *fusionPath != "" {
		*routingPath = filepath.Join(filepath.Dir(*fusionPath), "..", "..", "game_profiles", "default.json")
	}
	if *noGrips {
		*profilePath = ""
	}
	if *checkVoice || *list || (!unified && !*noGrips && *profilePath == "") || flags.NArg() != 0 || invalidLive || *duration < 0 || (*stream == "" && *duration != 0) {
		flags.Usage()
		return usageError{fmt.Errorf("invalid renderer arguments")}
	}
	// Standalone previews model trigger ducking even without trigger audio.
	channels := gripChannels | triggerChannels
	if *noGrips {
		channels = triggerChannels
	} else if *controls && *triggerPath == "" {
		channels = gripChannels
	}
	var grip liveGrip
	var preview *pressurePreview
	var loader gameLoader
	var files profileFiles
	var err error
	if unified {
		loader = gameLoader{path: *gamePath, dir: *dspDir, settings: settings, triggerPath: *triggerPath, voicePath: *voicePath,
			noGrips: *noGrips, noVoice: *noVoice, live: *stream != "", left: *left, right: *right, channels: channels, log: os.Stderr}
		settings, err := loader.load()
		if err != nil {
			return err
		}
		preview, files = settings.preview, settings.files
		if err := settings.apply(&grip, preview); err != nil {
			return err
		}
	} else {
		profile, err := loadProfile(*profilePath, *gainPath)
		if err != nil {
			return err
		}

		if *fusionPath != "" {
			grip.fusion, err = loadFusion(profile, *fusionPath, *noGrips)
		} else {
			grip.audio, err = xhaptics.NewStereoGrip(profile)
		}
		if err != nil {
			return err
		}
		preview, err = loadPressurePreview(*routingPath, *left, *right, channels)
		if err != nil {
			return err
		}
		if *triggerPath != "" {
			if grip.fusion == nil || preview == nil {
				return fmt.Errorf("-trigger-profile requires -fusion and -routing-profile")
			}
			grip.trigger, err = loadTrigger(*triggerPath, *routingPath)
			if err != nil {
				return err
			}
		}
	}
	if *controls {
		if *noGrips || !withRumble || preview == nil || *dynamic || *left != 0 || *right != 0 {
			return fmt.Errorf("-controls-stdin needs live grip Fusion without other pressure options")
		}
		preview.controls = new(liveControls)
		go preview.controls.read(os.Stdin)
	}
	if *dynamic {
		if *stream == "" || preview == nil || *left != 0 || *right != 0 {
			return fmt.Errorf("-pressure-stdin needs -stream and -routing-profile without fixed pressure")
		}
		preview.pressure = new(atomic.Uint32)
		go readPressure(os.Stdin, preview.pressure)
	}
	if !unified && *voicePath != "" {
		var voice xhaptics.VoiceProfile
		if err = readPreset(*voicePath, &voice); err != nil {
			return err
		}
		grip.voice, err = openVoice(voice, *stream != "")
		if err != nil {
			return err
		}
	}
	if *stream == "" {
		err = render(&grip, os.Stdin, os.Stdout, preview, *floatPCM)
	} else {
		ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
		var watchDone chan struct{}
		if *watch {
			ticker := time.NewTicker(250 * time.Millisecond)
			defer ticker.Stop()
			updates := make(chan *gameSettings)
			grip.updates = updates
			watchDone = make(chan struct{})
			go func() {
				defer close(watchDone)
				loader.watch(ctx, files, ticker.C, updates)
			}()
		}
		err = grip.run(ctx, *rumbleFD, serial, *duration, preview, os.Stdout)
		stop()
		if *watch {
			// Join the loader before closing a possibly disabled detector.
			<-watchDone
			grip.voice = loader.filter
		}
	}
	if grip.voice != nil {
		if closeErr := grip.voice.Close(); closeErr != nil {
			err = errors.Join(err, closeErr)
		}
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
	return err
}

func openVoice(p xhaptics.VoiceProfile, live bool) (*xhaptics.VoiceFilter, error) {
	if err := p.Validate(); err != nil {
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
		if err := readPreset(profilePath, &profile); err != nil {
			return profile, err
		}
	}
	if gainPath != "" {
		profile.AutoGain = new(xhaptics.AutoGainConfig)
		if err := readPreset(gainPath, profile.AutoGain); err != nil {
			return profile, err
		}
	}
	return profile, nil
}

func render(grip *liveGrip, src io.Reader, dst io.Writer, preview *pressurePreview, floatPCM bool) error {
	const audioFramesPerTick = xhaptics.SampleRate / xhaptics.MotorSampleRate
	frameSize := 4
	if floatPCM {
		frameSize = 8
	}
	raw := make([]byte, xhaptics.HopSize*frameSize)
	var limiter xhaptics.DefaultGripLimiter
	var inputFrames, writtenFrames, seq uint64
	gains := xhaptics.VoiceGains{Grip: 1, Trigger: 1}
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
		if grip.voice != nil && n != 0 {
			gains, err = grip.voice.Process(&input)
			if err != nil {
				return err
			}

		}
		block, _, _ := grip.process(seq, &input, xhaptics.RumbleSnapshot{}, gains)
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
