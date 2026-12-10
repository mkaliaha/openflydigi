# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

GO ?= go
RENDERER := ../bin/xhaptics-render

# Silero VAD v6.2.3. Embedded only in the optional voice build.
MODEL := models/silero_vad.onnx
SILERO_REV := 5cd7945676eb32225748052e2e6a0580e4686a08
MODEL_URL := https://raw.githubusercontent.com/snakers4/silero-vad/$(SILERO_REV)/src/silero_vad/data/silero_vad.onnx
MODEL_SHA256 := 1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3

.PHONY: build test clean model voice test-voice

build:
	mkdir -p $(dir $(RENDERER))
	$(GO) build -o $(RENDERER) ./cmd/xhaptics-render

voice: model
	mkdir -p $(dir $(RENDERER))
	CGO_ENABLED=1 $(GO) build -tags silero -o $(RENDERER) ./cmd/xhaptics-render

test:
	$(GO) test -count=1 ./...
	$(GO) vet ./...

test-voice: model
	CGO_ENABLED=1 $(GO) test -tags silero -count=1 ./...
	CGO_ENABLED=1 $(GO) vet -tags silero ./...

clean:
	rm -f $(RENDERER)

model:
	@set -eu; \
	if printf '%s  %s\n' '$(MODEL_SHA256)' '$(MODEL)' | sha256sum -c --status 2>/dev/null; then exit 0; fi; \
	mkdir -p $(dir $(MODEL)); \
	tmp=$$(mktemp "$(MODEL).XXXXXX"); \
	trap 'rm -f "$$tmp"' EXIT; \
	curl -fsSL '$(MODEL_URL)' -o "$$tmp"; \
	printf '%s  %s\n' '$(MODEL_SHA256)' "$$tmp" | sha256sum -c -; \
	mv "$$tmp" $(MODEL)
