package services

import (
	"encoding/json"
	"fmt"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"time"

	"finanzas-bot/internal/config"
)

type cacheEntry struct {
	rate      float64
	expiresAt time.Time
}

type CurrencyCache struct {
	mu      sync.Mutex
	entries map[string]cacheEntry
}

func NewCurrencyCache() *CurrencyCache {
	return &CurrencyCache{entries: make(map[string]cacheEntry)}
}

func (c *CurrencyCache) get(key string) (float64, bool) {
	c.mu.Lock()
	defer c.mu.Unlock()
	e, ok := c.entries[key]
	if !ok {
		return 0, false
	}
	if !time.Now().Before(e.expiresAt) {
		delete(c.entries, key)
		return 0, false
	}
	return e.rate, true
}

func (c *CurrencyCache) set(key string, rate float64, ttl time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if len(c.entries) >= 256 {
		for k := range c.entries {
			delete(c.entries, k)
			break
		}
	}
	c.entries[key] = cacheEntry{rate: rate, expiresAt: time.Now().Add(ttl)}
}

func ConsultarTipoCambio(client *http.Client, cache *CurrencyCache, monedaOrigen, monedaDestino, fecha string) float64 {
	origen := strings.ToUpper(strings.TrimSpace(monedaOrigen))
	destino := strings.ToUpper(strings.TrimSpace(monedaDestino))
	if origen == destino {
		return 1.0
	}

	todayStr := config.LimaTodayStr()
	isHistorical := fecha != "" && fecha < todayStr
	fechaKey := "live:" + todayStr
	if isHistorical {
		fechaKey = strings.TrimSpace(fecha)
	}
	cacheKey := origen + ":" + destino + ":" + fechaKey
	if r, ok := cache.get(cacheKey); ok {
		return r
	}

	if !isHistorical {
		req, _ := http.NewRequest("GET", "https://open.er-api.com/v6/latest/"+origen, nil)
		if resp, err := client.Do(req); err == nil {
			defer resp.Body.Close()
			if resp.StatusCode == 200 {
				var data struct {
					Result string             `json:"result"`
					Rates  map[string]float64 `json:"rates"`
				}
				if json.NewDecoder(resp.Body).Decode(&data) == nil && data.Result == "success" {
					if rate, ok := data.Rates[destino]; ok && rate > 0 {
						cache.set(cacheKey, rate, 15*time.Minute)
						return rate
					}
				}
			}
		}
	} else {
		serie := ""
		if origen == "USD" && destino == "PEN" {
			serie = "PD04637PD"
		} else if origen == "EUR" && destino == "PEN" {
			serie = "PD04647PD"
		}
		if serie != "" {
			if dt, err := time.Parse("2006-01-02", fecha); err == nil {
				ini := dt.AddDate(0, 0, -7).Format("2006-01-02")
				url := fmt.Sprintf("https://estadisticas.bcrp.gob.pe/estadisticas/series/api/%s/json/%s/%s/esp", serie, ini, fecha)
				req, _ := http.NewRequest("GET", url, nil)
				req.Header.Set("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
				if resp, err := client.Do(req); err == nil {
					defer resp.Body.Close()
					if resp.StatusCode == 200 {
						var data struct {
							Periods []struct {
								Values []string `json:"values"`
							} `json:"periods"`
						}
						if json.NewDecoder(resp.Body).Decode(&data) == nil {
							for i := len(data.Periods) - 1; i >= 0; i-- {
								vals := data.Periods[i].Values
								if len(vals) > 0 && vals[0] != "n.d." {
									if r, err := strconv.ParseFloat(vals[0], 64); err == nil && r > 0 {
										cache.set(cacheKey, r, 24*time.Hour)
										return r
									}
								}
							}
						}
					}
				}
			}
		}

		url := fmt.Sprintf("https://api.frankfurter.app/%s?from=%s&to=%s", fecha, origen, destino)
		req, _ := http.NewRequest("GET", url, nil)
		req.Header.Set("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
		if resp, err := client.Do(req); err == nil {
			defer resp.Body.Close()
			if resp.StatusCode == 200 {
				var data struct {
					Rates map[string]float64 `json:"rates"`
				}
				if json.NewDecoder(resp.Body).Decode(&data) == nil {
					if rate, ok := data.Rates[destino]; ok && rate > 0 {
						cache.set(cacheKey, rate, 24*time.Hour)
						return rate
					}
				}
			}
		}
	}

	switch origen + "->" + destino {
	case "USD->PEN":
		return 3.75
	case "EUR->PEN":
		return 4.05
	case "USD->EUR":
		return 0.92
	case "PEN->USD":
		return 0.27
	default:
		return 1.0
	}
}
