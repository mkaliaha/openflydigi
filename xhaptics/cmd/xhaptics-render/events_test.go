// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// Run the actual flag parser and process exits. Only the two synthetic
// PipeWire programs below are visible to the child.
func TestMain(m *testing.M) {
	if len(os.Args) > 1 && os.Args[1] == "test-renderer" {
		os.Args = os.Args[1:]
		main()
		return
	}
	os.Exit(m.Run())
}

type result struct {
	out    []byte
	log    string
	status int
	events []map[string]any
}

func (r result) check(t *testing.T, status int, names ...string) {
	t.Helper()
	got := []string{}
	for _, e := range r.events {
		if e["version"] != float64(1) {
			t.Fatalf("unversioned event %v", e)
		}
		got = append(got, fmt.Sprint(e["event"]))
	}
	if status != r.status || strings.Join(got, ",") != strings.Join(names, ",") {
		t.Fatalf("exit %d, events %v, want %d %v\n%s", r.status, got, status, names, r.log)
	}
	if len(got) > 0 && r.events[len(got)-1]["status"] != float64(status) {
		t.Fatalf("exit event doesn't match process status: %v", r.events)
	}
}

func invoke(t *testing.T, dir, events string, args ...string) result {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, os.Args[0], append([]string{"test-renderer"}, args...)...)
	cmd.Env = append(os.Environ(), "PATH="+dir, "OPENFLYDIGI_XHAPTICS_EVENTS="+events)
	var out, stderr bytes.Buffer
	cmd.Stdout, cmd.Stderr = &out, &stderr
	if err := cmd.Run(); err != nil && (cmd.ProcessState == nil || cmd.ProcessState.ExitCode() < 0) {
		t.Fatalf("child did not exit cleanly: %v\n%s", err, stderr.String())
	}
	r := result{out: out.Bytes(), log: stderr.String(), status: cmd.ProcessState.ExitCode()}
	for _, line := range strings.Split(r.log, "\n") {
		if data, ok := strings.CutPrefix(line, "XH_EVENT "); ok {
			var event map[string]any
			if err := json.Unmarshal([]byte(data), &event); err != nil {
				t.Fatal(err)
			}
			r.events = append(r.events, event)
		}
	}
	return r
}

func pipeWire(t *testing.T, input string) string {
	t.Helper()
	dir := t.TempDir()
	writeGameFile(t, filepath.Join(dir, "profile.json"), testProfile())
	dump := `echo '[{"type":"PipeWire:Interface:Node","info":{"props":{"media.class":"Stream/Output/Audio","object.serial":42,"application.name":"Game","node.name":"play","media.name":"audio"}}}]'`
	if err := os.WriteFile(filepath.Join(dir, "pw-dump"), []byte("#!/bin/sh\n"+dump+"\n"), 0700); err != nil {
		t.Fatal(err)
	}
	if input != "" {
		if err := os.WriteFile(filepath.Join(dir, "pw-record"), []byte("#!/bin/sh\n"+input+"\n"), 0700); err != nil {
			t.Fatal(err)
		}
	}
	return dir
}

func TestListingProtocol(t *testing.T) {
	dir := pipeWire(t, "")
	r := invoke(t, dir, "1", "-list")
	r.check(t, 0)
	var got struct {
		Version int
		Streams []playback
	}
	if err := json.Unmarshal(r.out, &got); err != nil || got.Version != 1 || len(got.Streams) != 1 || got.Streams[0] != (playback{42, "Stream/Output/Audio", "Game", "play", "audio"}) {
		t.Fatalf("bad stream inventory %q: %v", r.out, err)
	}
	old := invoke(t, dir, "", "-list")
	old.check(t, 0)
	if string(old.out) != "42\t\"Game\"\t\"play\"\t\"audio\"\n" {
		t.Fatalf("legacy listing %q", old.out)
	}
	if err := os.WriteFile(filepath.Join(dir, "pw-dump"), []byte("#!/bin/sh\necho '[]'\n"), 0700); err != nil {
		t.Fatal(err)
	}
	r = invoke(t, dir, "1", "-list")
	if err := json.Unmarshal(r.out, &got); err != nil || got.Streams == nil || len(got.Streams) > 0 {
		t.Fatalf("empty stream inventory %q: %v", r.out, err)
	}
}

func TestCaptureEvents(t *testing.T) {
	t.Setenv("OPENFLYDIGI_XHAPTICS_STATS", "1")
	for _, tc := range []struct{ name, child string }{
		{"missing", ""}, {"empty", "exit 1"}, {"partial", "/usr/bin/head -c 4095 /dev/zero"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dir := pipeWire(t, tc.child)
			r := invoke(t, dir, "1", "-stream", "42", "-profile", filepath.Join(dir, "profile.json"))
			r.check(t, 1, "startup", "failure", "exit")
			if r.events[1]["code"] != "renderer" || len(r.out) > 0 || strings.Contains(r.log, "Capturing") {
				t.Fatalf("announced missing audio: %s", r.log)
			}
		})
	}

	dir := pipeWire(t, "printf warning >&2; /usr/bin/head -c 21 /dev/zero; /usr/bin/head -c 4075 /dev/zero; exit 7")
	args := []string{"-stream", "42", "-profile", filepath.Join(dir, "profile.json")}
	r := invoke(t, dir, "1", args...)
	r.check(t, 1, "startup", "capture_ready", "levels", "failure", "exit")
	if r.events[1]["serial"] != float64(42) || r.events[2]["input"] != float64(0) ||
		r.events[2]["voice"] != false || r.events[3]["code"] != "capture_ended" || strings.Contains(r.log, "XH_STATS ") {
		t.Fatal(r.log)
	}
	old := invoke(t, dir, "", args...)
	old.check(t, 1)
	if len(r.out) == 0 || !bytes.Equal(r.out, old.out) || !strings.Contains(old.log, "Capturing") || !strings.Contains(old.log, "XH_STATS ") {
		t.Fatalf("legacy playback %d bytes: %s", len(old.out), old.log)
	}

	t.Setenv("OPENFLYDIGI_XHAPTICS_STATS", "")
	plain := invoke(t, dir, "", args...)
	plain.check(t, 1)
	if !bytes.Equal(plain.out, old.out) || !strings.Contains(plain.log, "Capturing") || strings.Contains(plain.log, "XH_STATS ") {
		t.Fatalf("ordinary CLI playback %d bytes: %s", len(plain.out), plain.log)
	}
}

func TestHorizonEvents(t *testing.T) {
	// Bind only on loopback. A busy port must fail without claiming to wait.
	conn, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	args := []string{"forza-monitor", "-port", fmt.Sprint(conn.LocalAddr().(*net.UDPAddr).Port), "-duration", "20ms"}
	dir := t.TempDir()
	busy := invoke(t, dir, "1", args...)
	busy.check(t, 1, "startup", "failure", "exit")
	if err := conn.Close(); err != nil {
		t.Fatal(err)
	}
	ready := invoke(t, dir, "1", args...)
	ready.check(t, 0, "startup", "waiting", "exit")
	if !strings.Contains(ready.log, "Waiting for Horizon Data Out") {
		t.Fatal(ready.log)
	}
}

func TestUsageStillExitsTwo(t *testing.T) {
	for _, args := range [][]string{{"-stream", "0"}, {"-nonexistent-option"}} {
		r := invoke(t, t.TempDir(), "1", args...)
		r.check(t, 2, "startup", "failure", "exit")
	}
}

func TestSlowMeterReader(t *testing.T) {
	t.Setenv("OPENFLYDIGI_XHAPTICS_EVENTS", "1")
	src, dst := io.Pipe()
	defer src.Close()
	defer dst.Close()
	meter := newMeters(dst, &playback{Serial: 23})
	progressed := make(chan struct{})
	done := make(chan struct{})
	go func() {
		defer close(done)
		start := time.Now()
		for seq := range 500 {
			meter.update(start.Add(time.Duration(seq)*time.Second), 1, nil, false)
		}
		close(progressed)
		meter.close()
	}()
	select {
	case <-progressed:
	case <-time.After(2 * time.Second):
		t.Fatal("blocked diagnostics stalled the audio loop")
	}
	src.Close()
	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("meter did not terminate after losing its reader")
	}
}
