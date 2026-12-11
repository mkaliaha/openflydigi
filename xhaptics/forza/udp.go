// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"context"
	"encoding/binary"
	"errors"
	"io"
	"net"
	"os"
	"time"
)

// Listen binds only the IPv4 loopback interface. A second owner (including
// the Apex 5 adapter) must fail rather than splitting the game's packets.
func Listen(port int) (*net.UDPConn, error) {
	return net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1), Port: port})
}

// Snapshot reports input health separately from the game's pause/menu flag.
type Snapshot struct {
	Frame              Frame
	Fresh              bool
	Accepted, Rejected uint64
}

// Receive samples the latest datagram at the motor clock. Polling deadlines
// keep silence and cancellation observable even when the game stops sending.
// Missed ticks are skipped so a delayed consumer cannot burst stale output.
// An optional trace stores accepted packets with a monotonic timestamp and
// length, both little endian. It never contains network addresses.
func Receive(ctx context.Context, conn *net.UDPConn, trace io.Writer, update func(Frame, time.Duration), tick func(Snapshot) error) error {
	var stream Stream
	var state Snapshot
	var buf [65536]byte
	start := time.Now()
	next := start.Add(Period)
	for ctx.Err() == nil {
		if err := conn.SetReadDeadline(next); err != nil {
			return err
		}
		for time.Now().Before(next) {
			n, _, err := conn.ReadFromUDP(buf[:])
			if errors.Is(err, os.ErrDeadlineExceeded) {
				break
			}
			if err != nil {
				return err
			}
			now := time.Now()
			if stream.Push(buf[:n], now) {
				if trace != nil {
					var header [10]byte
					binary.LittleEndian.PutUint64(header[:], uint64(now.Sub(start)))
					binary.LittleEndian.PutUint16(header[8:], uint16(n))
					if _, err := trace.Write(header[:]); err != nil {
						return err
					}
					if _, err := trace.Write(buf[:n]); err != nil {
						return err
					}
				}
				if update != nil {
					update(stream.latest, now.Sub(start))
				}
				state.Accepted++
			} else {
				state.Rejected++
			}
		}
		if ctx.Err() != nil {
			break
		}
		now := time.Now()
		state.Frame, state.Fresh = stream.Latest(now)
		if err := tick(state); err != nil {
			return err
		}
		next = next.Add((1 + time.Since(next)/Period) * Period)
	}
	return nil
}
