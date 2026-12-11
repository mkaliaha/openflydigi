// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"context"
	"encoding/binary"
	"io"
	"net"
	"sync"
	"time"
)

// Listen binds only the IPv4 loopback interface. A second owner (including
// the Apex 5 adapter) must fail rather than splitting the game's packets.
func Listen(port int) (*net.UDPConn, error) {
	return net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1), Port: port})
}

// Snapshot reports input health separately from the game's pause/menu flag.
type Snapshot struct {
	Elapsed            time.Duration
	Frame              Frame
	Fresh              bool
	Accepted, Rejected uint64
}

// Receive samples telemetry at the motor clock. Both callbacks run serially.
func Receive(ctx context.Context, conn *net.UDPConn, trace io.Writer, update func(Frame, time.Duration), tick func(Snapshot) error) error {
	return ReceiveWithOutput(ctx, conn, trace, update, func(s Snapshot) func() error {
		err := tick(s)
		return func() error { return err }
	})
}

// ReceiveWithOutput lets a renderer prepare a tick under the same lock as its
// input callback, then deliver that tick while the UDP reader continues applying
// frames. The native motor worker also releases its lock before writing to HID.
func ReceiveWithOutput(ctx context.Context, conn *net.UDPConn, trace io.Writer, update func(Frame, time.Duration), prepare func(Snapshot) func() error) error {
	var mu sync.Mutex
	var stream Stream
	var state Snapshot
	start := time.Now()
	push := func(data []byte, now time.Time) bool {
		mu.Lock()
		defer mu.Unlock()
		if len(data) > 1024 || !stream.Push(data, now) {
			state.Rejected++
			return false
		}
		state.Accepted++
		if update != nil {
			update(stream.latest, now.Sub(start))
		}
		return true
	}
	readerDone := make(chan struct{})
	var readErr error
	go func() {
		readErr = readDatagrams(conn, start, trace, push)
		close(readerDone)
	}()
	defer func() {
		// Interrupt an idle reader before giving the caller its socket back.
		conn.SetReadDeadline(time.Now())
		<-readerDone
		conn.SetReadDeadline(time.Time{})
	}()
	next := start
	timer := time.NewTimer(0)
	defer timer.Stop()
	for ctx.Err() == nil {
		select {
		case <-ctx.Done():
			return nil
		case <-readerDone:
			return readErr
		case <-timer.C:
			mu.Lock()
			now := time.Now()
			next = nextMotorTick(next, now)
			state.Elapsed = now.Sub(start)
			state.Frame, state.Fresh = stream.Latest(now)
			deliver := prepare(state)
			mu.Unlock()
			if deliver != nil {
				if err := deliver(); err != nil {
					return err
				}
			}
			timer.Reset(time.Until(next))
		}
	}
	return nil
}

func readDatagrams(conn *net.UDPConn, start time.Time, trace io.Writer, push func([]byte, time.Time) bool) error {
	// Native recvfrom drops WSAEMSGSIZE above 1024 bytes. Linux reports the
	// truncated length, so reserve an extra byte after the capture header.
	var buf [10 + 1025]byte
	for {
		n, _, err := conn.ReadFromUDP(buf[10:])
		if err != nil {
			return err
		}
		now := time.Now()
		if push(buf[10:10+n], now) && trace != nil {
			binary.LittleEndian.PutUint64(buf[:8], uint64(now.Sub(start)))
			binary.LittleEndian.PutUint16(buf[8:10], uint16(n))
			written, err := trace.Write(buf[:10+n])
			if err != nil {
				return err
			}
			if written != 10+n {
				return io.ErrShortWrite
			}
		}
	}
}

// 1ede90 waits for the next 8 ms boundary, then checks the clock again.
// A delay of more than two full periods beyond that boundary resets the
// schedule. Shorter delays keep the phase and can produce catch-up ticks.
func nextMotorTick(scheduled, actual time.Time) time.Time {
	if actual.Sub(scheduled) > 2*Period {
		scheduled = actual
	}
	return scheduled.Add(Period)
}
