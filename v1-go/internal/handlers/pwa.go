package handlers

import (
	"bytes"
	"image"
	"image/color"
	"image/png"
	"math"
	"mime"
	"net/http"
	"os"
	"path"
	"path/filepath"
	"strings"
	"sync"

	"github.com/go-chi/chi/v5"
)

var (
	iconCacheMu sync.Mutex
	iconCache   = map[int][]byte{}
)

func renderAppIconPNG(size int) []byte {
	iconCacheMu.Lock()
	defer iconCacheMu.Unlock()
	if b, ok := iconCache[size]; ok {
		return b
	}

	img := image.NewNRGBA(image.Rect(0, 0, size, size))
	fSize := float64(size)
	for y := 0; y < size; y++ {
		for x := 0; x < size; x++ {
			u := float64(x) / fSize
			v := float64(y) / fSize

			// Fondo degradado iOS dark indigo -> violeta
			t := math.Min(1, math.Max(0, 0.55*u+0.65*v-0.08))
			r := uint8(18 + t*95)
			g := uint8(16 + t*34)
			b := uint8(42 + t*185)
			a := uint8(255)

			// Cuerpo de billetera centrada con esquinas suaves
			wx0, wx1 := 0.22, 0.78
			wy0, wy1 := 0.30, 0.72
			if u >= wx0 && u <= wx1 && v >= wy0 && v <= wy1 {
				// Esquinas de billetera
				corner := 0.08
				inside := true
				if u < wx0+corner && v < wy0+corner {
					inside = math.Hypot(u-(wx0+corner), v-(wy0+corner)) <= corner
				} else if u > wx1-corner && v < wy0+corner {
					inside = math.Hypot(u-(wx1-corner), v-(wy0+corner)) <= corner
				} else if u < wx0+corner && v > wy1-corner {
					inside = math.Hypot(u-(wx0+corner), v-(wy1-corner)) <= corner
				} else if u > wx1-corner && v > wy1-corner {
					inside = math.Hypot(u-(wx1-corner), v-(wy1-corner)) <= corner
				}
				if inside {
					r, g, b = 248, 250, 252
				}
			}

			// Solapa superior sutil
			if u >= 0.25 && u <= 0.72 && v >= 0.23 && v <= 0.28 {
				r, g, b = 221, 214, 254
			}

			// Broche / indicador lateral circular
			if math.Hypot(u-0.66, v-0.51) <= 0.055 {
				r, g, b = 124, 58, 237
			}

			img.SetNRGBA(x, y, color.NRGBA{R: r, G: g, B: b, A: a})
		}
	}

	var buf bytes.Buffer
	_ = png.Encode(&buf, img)
	out := buf.Bytes()
	iconCache[size] = out
	return out
}

func (s *Server) iconHandler(size int) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		b := renderAppIconPNG(size)
		w.Header().Set("Content-Type", "image/png")
		w.Header().Set("Cache-Control", "public, max-age=86400")
		_, _ = w.Write(b)
	}
}

func (s *Server) serveStaticNamed(w http.ResponseWriter, relPath, contentType, cacheControl string, extraHeaders map[string]string) {
	baseDir := filepath.Clean(s.Settings.StaticDir)
	fullPath := filepath.Clean(filepath.Join(baseDir, relPath))
	if !strings.HasPrefix(fullPath, baseDir+string(os.PathSeparator)) && fullPath != baseDir {
		writeErr(w, http.StatusForbidden, "Ruta no permitida.")
		return
	}
	b, err := os.ReadFile(fullPath)
	if err != nil {
		writeErr(w, http.StatusNotFound, "Recurso estático no encontrado.")
		return
	}
	if contentType != "" {
		w.Header().Set("Content-Type", contentType)
	}
	if cacheControl != "" {
		w.Header().Set("Cache-Control", cacheControl)
	}
	for k, v := range extraHeaders {
		w.Header().Set(k, v)
	}
	_, _ = w.Write(b)
}

func (s *Server) manifest(w http.ResponseWriter, r *http.Request) {
	s.serveStaticNamed(w, "manifest.webmanifest", "application/manifest+json; charset=utf-8", "no-cache", nil)
}

func (s *Server) serviceWorker(w http.ResponseWriter, r *http.Request) {
	s.serveStaticNamed(
		w,
		"sw.js",
		"application/javascript; charset=utf-8",
		"no-cache",
		map[string]string{"Service-Worker-Allowed": "/"},
	)
}

func contentTypeForExt(ext string) string {
	switch strings.ToLower(ext) {
	case ".css":
		return "text/css; charset=utf-8"
	case ".js", ".mjs":
		return "application/javascript; charset=utf-8"
	case ".svg":
		return "image/svg+xml"
	case ".png":
		return "image/png"
	case ".webmanifest":
		return "application/manifest+json; charset=utf-8"
	case ".json":
		return "application/json; charset=utf-8"
	default:
		if mt := mime.TypeByExtension(ext); mt != "" {
			return mt
		}
		return "application/octet-stream"
	}
}

func (s *Server) staticAsset(w http.ResponseWriter, r *http.Request) {
	wildcard := strings.TrimPrefix(chi.URLParam(r, "*"), "/")
	cleaned := strings.TrimPrefix(path.Clean("/"+wildcard), "/")
	if cleaned == "" || cleaned == "." || strings.Contains(cleaned, "..") {
		writeErr(w, http.StatusBadRequest, "Ruta inválida.")
		return
	}
	baseDir := filepath.Clean(s.Settings.StaticDir)
	fullPath := filepath.Clean(filepath.Join(baseDir, filepath.FromSlash(cleaned)))
	if !strings.HasPrefix(fullPath, baseDir+string(os.PathSeparator)) {
		writeErr(w, http.StatusForbidden, "Acceso denegado.")
		return
	}
	info, err := os.Stat(fullPath)
	if err != nil || info.IsDir() {
		writeErr(w, http.StatusNotFound, "Archivo estático no encontrado.")
		return
	}
	b, err := os.ReadFile(fullPath)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, "No se pudo leer el archivo.")
		return
	}
	w.Header().Set("Content-Type", contentTypeForExt(filepath.Ext(fullPath)))
	w.Header().Set("Cache-Control", "public, max-age=300, must-revalidate")
	_, _ = w.Write(b)
}
