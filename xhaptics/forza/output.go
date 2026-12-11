// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import "time"

const Period = 8 * time.Millisecond

// Block is one packet of biased 1 kHz samples. Silence is 128.
type Block [8]byte

func silence() Block { return Block{128, 128, 128, 128, 128, 128, 128, 128} }

func (b Block) peak() int {
	n := 0
	for _, v := range b {
		n = max(n, int(v)-128, 128-int(v))
	}
	return n
}

// Select returns the two selector bits and the shared trigger column for
// command 0x57. Pro firmware 9.0.8.6 can play this column on both pressed
// triggers regardless of the selector. Preserve the engine's wire behavior.
func Select(left, right Block) (selector byte, samples Block, enabled bool) {
	l, r := left.peak(), right.peak()
	switch {
	case max(l, r) <= 1:
		return 0, silence(), false
	case left == right:
		return 2, right, true
	case l > r:
		return 0, left, true
	default:
		return 1, right, true
	}
}

func grip(v byte) byte { return byte(min(255, max(0, 128+2*(int(v)-128)))) }

// Output assembles the control byte and interleaved samples, before HID framing.
func Output(lt, rt, left, right Block, grips bool) (payload [25]byte) {
	selector, trigger, on := Select(lt, rt)
	payload[0] = 0x80
	if on {
		payload[0] |= 4 | selector
	}
	if grips {
		payload[0] |= 0x18
	}
	// The enables gate the actuators. The packet builder still copies
	// both scaled grip columns, including on a trigger-only controller.
	for i, v := range trigger {
		payload[1+3*i], payload[2+3*i], payload[3+3*i] = v, grip(left[i]), grip(right[i])
	}
	return
}
