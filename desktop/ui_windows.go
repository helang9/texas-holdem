package main

import (
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"unsafe"
)

func findCLI() string {
	home, _ := os.UserHomeDir()
	candidates := []string{filepath.Join(home, ".local", "bin", "claude.exe"), filepath.Join(os.Getenv("APPDATA"), "npm", "node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe")}
	if p, e := exec.LookPath("claude.exe"); e == nil {
		candidates = append(candidates, p)
	}
	for _, p := range candidates {
		if filepath.IsAbs(p) {
			if f, e := os.Stat(p); e == nil && f.Mode().IsRegular() {
				return p
			}
		}
	}
	return ""
}
func hide(cmd *exec.Cmd)   { cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true} }
func ptr(s string) *uint16 { p, _ := syscall.UTF16PtrFromString(s); return p }
func openUI(url string) error {
	shell := syscall.NewLazyDLL("shell32.dll").NewProc("ShellExecuteW")
	result, _, _ := shell.Call(0, uintptr(unsafe.Pointer(ptr("open"))), uintptr(unsafe.Pointer(ptr(url))), 0, 0, 1)
	if result <= 32 {
		return errors.New("无法打开默认浏览器")
	}
	return nil
}
func alert(message string) {
	syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(ptr(message))), uintptr(unsafe.Pointer(ptr("Poker AI Lab"))), 16)
}
