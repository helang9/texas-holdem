package main

import (
	"context"
	"crypto/rand"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

//go:embed PokerAILab.html
var ui []byte

//go:embed review.txt
var prompt string

type session struct {
	Host, Path, Dir, CLI string
	saveMu               sync.Mutex
	active               atomic.Int64
	reviewing            atomic.Bool
	stop                 chan struct{}
}

func (s *session) touch() { s.active.Store(time.Now().Unix()) }
func (s *session) stopServer() {
	select {
	case s.stop <- struct{}{}:
	default:
	}
}
func (s *session) serve(w http.ResponseWriter, r *http.Request) {
	h := w.Header()
	h.Set("Referrer-Policy", "no-referrer")
	h.Set("Cache-Control", "no-store")
	h.Set("X-Frame-Options", "DENY")
	h.Set("X-Content-Type-Options", "nosniff")
	h.Set("Content-Security-Policy", "frame-ancestors 'none'")
	if r.Host != s.Host || !strings.HasPrefix(r.URL.Path, s.Path) {
		http.NotFound(w, r)
		return
	}
	route := strings.TrimPrefix(r.URL.Path, s.Path)
	if route == "" && r.Method == "GET" {
		s.touch()
		h.Set("Content-Type", "text/html; charset=utf-8")
		w.Write(ui)
		return
	}
	if r.Method != "POST" || r.Header.Get("Origin") != "http://"+s.Host || r.Header.Get("X-Lab") != "R02" || r.Header.Get("Content-Type") != "application/json" {
		http.Error(w, "Forbidden", 403)
		return
	}
	s.touch()
	h.Set("Content-Type", "application/json")
	send := func(v any) { json.NewEncoder(w).Encode(v) }
	file := filepath.Join(s.Dir, "review.json")
	switch route {
	case "ping":
		send(true)
	case "quit":
		if s.reviewing.Load() {
			http.Error(w, "请等待审查完成", 409)
			return
		}
		send(true)
		s.stopServer()
	case "open":
		s.saveMu.Lock()
		defer s.saveMu.Unlock()
		b, err := os.ReadFile(file)
		if errors.Is(err, os.ErrNotExist) {
			b = []byte("null")
		} else if err != nil || !json.Valid(b) {
			http.Error(w, "读取失败", 500)
			return
		}
		send(map[string]any{"state": json.RawMessage(b), "claude": s.CLI != ""})
	case "save":
		data, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 1024*1024))
		if err != nil || !json.Valid(data) {
			http.Error(w, "存档无效", 400)
			return
		}
		s.saveMu.Lock()
		defer s.saveMu.Unlock()
		tmp, err := os.CreateTemp(s.Dir, "state-*")
		if err == nil {
			defer os.Remove(tmp.Name())
			_, err = tmp.Write(data)
			if e := tmp.Close(); err == nil {
				err = e
			}
			if err == nil {
				err = os.Rename(tmp.Name(), file)
			}
		}
		if err != nil {
			http.Error(w, "存档失败", 500)
			return
		}
		send(true)
	case "review":
		if s.CLI == "" {
			http.Error(w, "未安装 Claude Code", 503)
			return
		}
		if !s.reviewing.CompareAndSwap(false, true) {
			http.Error(w, "审查正在进行", 409)
			return
		}
		defer s.reviewing.Store(false)
		// Only the embedded review instructions are ever sent. No user-supplied command or path.
		result, err := s.review(r.Context())
		if err != nil {
			http.Error(w, err.Error(), 503)
			return
		}
		send(map[string]string{"text": result})
	default:
		http.NotFound(w, r)
	}
}
func (s *session) review(parent context.Context) (string, error) {
	ctx, cancel := context.WithTimeout(parent, 6*time.Minute)
	defer cancel()
	tmp, e := os.MkdirTemp("", "PokerLab-")
	if e != nil {
		return "", errors.New("无法建立临时目录")
	}
	defer os.RemoveAll(tmp)
	cmd := exec.CommandContext(ctx, s.CLI, "-p", "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence", "--output-format", "text")
	cmd.Dir = tmp
	cmd.Stdin = strings.NewReader(prompt)
	cmd.Env = append(os.Environ(), "DISABLE_AUTOUPDATER=1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1")
	hide(cmd)
	out, err := cmd.Output()
	if ctx.Err() != nil {
		return "", errors.New("审查超时或已中断")
	}
	text := strings.TrimSpace(string(out))
	if err != nil || text == "" {
		return "", errors.New("请检查 Claude Code 的版本、登录状态、配额和网络。")
	}
	if len(text) > 500000 {
		return "", errors.New("回复太长，无法在本地保存。")
	}
	return text, nil
}
func run() error {
	dir, err := os.UserCacheDir()
	if err != nil {
		return err
	}
	dir = filepath.Join(dir, "PokerAILab")
	if err = os.MkdirAll(dir, 0700); err != nil {
		return err
	}
	l, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		return err
	}
	defer l.Close()
	var key [24]byte
	if _, err = rand.Read(key[:]); err != nil {
		return err
	}
	s := session{Dir: dir, CLI: findCLI(), Host: l.Addr().String(), Path: "/" + hex.EncodeToString(key[:]) + "/", stop: make(chan struct{}, 1)}
	s.touch()
	server := http.Server{Handler: http.HandlerFunc(s.serve), ReadHeaderTimeout: 4 * time.Second, ReadTimeout: 15 * time.Second, WriteTimeout: 7 * time.Minute, IdleTimeout: 70 * time.Second}
	failures := make(chan error, 1)
	go func() { failures <- server.Serve(l) }()
	if err = openUI("http://" + s.Host + s.Path); err != nil {
		return err
	}
	ticker := time.NewTicker(20 * time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-ticker.C:
			if !s.reviewing.Load() && time.Now().Unix()-s.active.Load() >= 600 {
				s.stopServer()
			}
		case <-s.stop:
			ctx, done := context.WithTimeout(context.Background(), 3*time.Second)
			defer done()
			return server.Shutdown(ctx)
		case err := <-failures:
			return err
		}
	}
}
func main() {
	if e := run(); e != nil {
		alert(fmt.Sprintf("启动失败，请使用单文件网页版。\n%v", e))
	}
}
