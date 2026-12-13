package services

import (
	"encoding/json"
	"sync"
)

type WsManager struct {
	mu    sync.RWMutex
	conns map[uint64]chan string
	next  uint64
}

func NewWsManager() *WsManager {
	return &WsManager{conns: make(map[uint64]chan string)}
}

func (m *WsManager) Register() (uint64, chan string) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.next++
	id := m.next
	ch := make(chan string, 32)
	m.conns[id] = ch
	return id, ch
}

func (m *WsManager) Unregister(id uint64) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if ch, ok := m.conns[id]; ok {
		delete(m.conns, id)
		close(ch)
	}
}

func (m *WsManager) Broadcast(event string, data any) {
	if data == nil {
		data = map[string]any{}
	}
	b, err := json.Marshal(map[string]any{"event": event, "data": data})
	if err != nil {
		return
	}
	msg := string(b)
	m.mu.RLock()
	var stale []uint64
	for id, ch := range m.conns {
		select {
		case ch <- msg:
		default:
			stale = append(stale, id)
		}
	}
	m.mu.RUnlock()

	if len(stale) > 0 {
		m.mu.Lock()
		for _, id := range stale {
			if ch, ok := m.conns[id]; ok {
				delete(m.conns, id)
				close(ch)
			}
		}
		m.mu.Unlock()
	}
}
