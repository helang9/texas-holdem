// Development harness for testing the embedded UI without launching a desktop browser.
package main

import (
	"fmt"
	"os"
	"os/exec"
)

func hide(cmd *exec.Cmd)      {}
func findCLI() string         { return os.Getenv("LAB_TEST_CLI") }
func openUI(url string) error { fmt.Println(url); return nil }
func alert(s string)          { fmt.Fprintln(os.Stderr, s); os.Exit(1) }
