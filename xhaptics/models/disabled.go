// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

//go:build !silero

package models

import (
	"errors"

	"github.com/mkaliaha/openflydigi/xhaptics"
)

const Available = false

func Open() (xhaptics.VoiceDetector, error) {
	return nil, errors.New("voice filtering requires a renderer built with make -C xhaptics voice")
}
