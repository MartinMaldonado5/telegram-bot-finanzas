package services

import (
	"encoding/json"
	"sync"
)

type wsClient struct {
	userID string
	ch     chan string
}

type WsManager struct {
	mu    sync.RWMutex
	conns map[uint64]wsClient
	next  uint64
}

func NewWsManager() *WsManager {
	return &WsManager{conns: make(map[uint64]wsClient)}
}

func (m *WsManager) Register(userID string) (uint64, chan string) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.next++
	id := m.next
	ch := make(chan string, 32)
	m.conns[id] = wsClient{userID: userID, ch: ch}
	return id, ch
}

func (m *WsManager) Unregister(id uint64) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if client, ok := m.conns[id]; ok {
		delete(m.conns, id)
		close(client.ch)
	}
}

func (m *WsManager) BroadcastToUser(userID, event string, data any) {
	if userID == "" {
		return
	}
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
	for id, client := range m.conns {
		if client.userID != userID {
			continue
		}
		select {
		case client.ch <- msg:
		default:
			stale = append(stale, id)
		}
	}
	m.mu.RUnlock()

	if len(stale) > 0 {
		m.mu.Lock()
		for _, id := range stale {
			if client, ok := m.conns[id]; ok {
				delete(m.conns, id)
				close(client.ch)
			}
		}
		m.mu.Unlock()
	}
}
