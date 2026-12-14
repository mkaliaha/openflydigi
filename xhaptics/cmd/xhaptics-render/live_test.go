// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"io"
	"math"
	"os"
	"strconv"
	"testing"
	"testing/iotest"
	"time"
)

func TestPlaybackOnly(t *testing.T) {
	nodes, err := parseStreams([]byte(`[
 {"type":"PipeWire:Interface:Node","id":12,"info":{"props":{"media.class":"Stream/Output/Audio","object.serial":99,"application.name":"Game"}}},
 {"type":"PipeWire:Interface:Node","info":{"props":{"media.class":"Audio/Source","object.serial":10}}},
 {"type":"PipeWire:Interface:Node","info":{"props":{"media.class":"Audio/Sink","object.serial":11}}},
 {"type":"PipeWire:Interface:Node","info":{"props":{"media.class":"Stream/Input/Audio","object.serial":12}}},
 {"type":"PipeWire:Interface:Client","info":{"props":{"media.class":"Stream/Output/Audio","object.serial":13}}}
 ]`))
	if err != nil || len(nodes) != 1 || nodes[0].Serial != 99 || nodes[0].App != "Game" {
		t.Fatalf("nodes=%v err=%v", nodes, err)
	}
}

func TestReadHopsEvictsOldest(t *testing.T) {
	q := make(chan audioHop, 2)
	raw := make([]byte, 5*hopBytes+128)
	for i := range raw {
		raw[i] = byte(i / hopBytes)
	}
	if err := readHops(iotest.OneByteReader(bytes.NewReader(raw)), q, new(rumbleReader)); err != nil {
		t.Fatal(err)
	}
	for _, seq := range []uint64{3, 4} {
		h, ok := <-q
		if !ok || h.seq != seq || !bytes.Equal(h.raw[:], bytes.Repeat([]byte{byte(seq)}, hopBytes)) {
			t.Fatalf("expected intact hop %d, got %d", seq, h.seq)
		}
	}
	if _, ok := <-q; ok {
		t.Fatal("partial final hop delivered")
	}
}

func TestLiveMatchesOffline(t *testing.T) {
	pcm := make([]byte, 3*hopBytes)
	for i := range len(pcm) / 8 {
		binary.LittleEndian.PutUint32(pcm[8*i:], math.Float32bits(float32(math.Sin(float64(i)*0.15))))
	}
	var got, want bytes.Buffer
	stats, err := live(&liveGrip{audio: testGrip(t)}, io.NopCloser(iotest.HalfReader(bytes.NewReader(pcm))), &got, nil)
	if err != nil {
		t.Fatal(err)
	}
	if err := render(&liveGrip{audio: testGrip(t)}, bytes.NewReader(pcm), &want, nil, true); err != nil {
		t.Fatal(err)
	}
	if stats.ticks != 32 || stats.hops != 3 || stats.dropped != 0 || stats.peak[0] == 0 || stats.peak[1] != 0 || got.Len() != 32*8 || !bytes.Equal(got.Bytes(), want.Bytes()[:32*8]) {
		t.Fatalf("unexpected live output: %v", stats)
	}
}

func TestLiveDiscontinuity(t *testing.T) {
	for _, skip := range []uint64{0, 3} {
		q := make(chan audioHop, 4)
		now := time.Now()
		var loud audioHop
		for i := range hopBytes / 4 {
			binary.LittleEndian.PutUint32(loud.raw[4*i:], math.Float32bits(float32(math.Sin(float64(i)*.1))))
		}
		for i := range uint64(2) {
			loud.seq = i
			loud.received = now
			q <- loud
		}
		if skip == 0 {
			now = now.Add(time.Second)
		}
		for i := range uint64(2) {
			q <- audioHop{seq: 2 + skip + i, received: now}
		}
		close(q)
		var out bytes.Buffer
		s, err := processHops(&liveGrip{audio: testGrip(t)}, q, &out, nil)
		if err != nil || s.resets != 1 || s.dropped != skip || s.ticks != 42 || s.peak[0] == 0 || !bytes.Equal(out.Bytes()[21*8:], make([]byte, 21*8)) {
			t.Fatalf("gap %d: %v err=%v", skip, s, err)
		}
	}
}

// TestPipeWireReplay is opt-in. Keep the selected game's PCM in memory
// only long enough to compare live output with a finite offline render.
func TestPipeWireReplay(t *testing.T) {
	value := os.Getenv("XHAPTICS_TEST_SERIAL")
	if value == "" {
		t.Skip("set XHAPTICS_TEST_SERIAL and XHAPTICS_TEST_PROFILE for live capture")
	}
	serial, err := strconv.ParseUint(value, 10, 64)
	if err != nil {
		t.Fatal(err)
	}
	grip, err := loadGrip(os.Getenv("XHAPTICS_TEST_PROFILE"), "")
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	cmd, _, err := recorder(ctx, serial)
	if err != nil {
		t.Fatal(err)
	}
	pipe, err := cmd.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	var pcm, got, want bytes.Buffer
	src := struct {
		io.Reader
		io.Closer
	}{io.TeeReader(pipe, &pcm), pipe}
	stats, err := live(&liveGrip{audio: grip}, src, &got, nil)
	waitErr := cmd.Wait()
	t.Log(stats)
	if err != nil || ctx.Err() != context.DeadlineExceeded || stats.resets != 0 || stats.hops == 0 {
		t.Fatalf("incomplete capture: read=%v recorder=%v", err, waitErr)
	}
	grip.Reset()
	if err := render(&liveGrip{audio: grip}, &pcm, &want, nil, true); err != nil {
		t.Fatal(err)
	}
	// The offline renderer also flushes the last hop and any partial tail.
	if got.Len() != int(stats.hops)*512/48*8 || got.Len() > want.Len() || !bytes.Equal(got.Bytes(), want.Bytes()[:got.Len()]) {
		t.Fatalf("live output differs from replay (%d live bytes, %d offline)", got.Len(), want.Len())
	}
	if stats.inputPeak == 0 {
		t.Fatal("no audio signal from selected stream")
	}
	if max(stats.peak[0], stats.peak[1]) < 1e-6 {
		t.Skip("live and offline output match, but no meaningful grip signal. Repeat during active gameplay")
	}
}
