// The post-shutdown reader only needs to wait for exec and stream one fixed file.
package main

import (
	"io"
	"os"
	"time"
)

func main() {
	if len(os.Args) != 2 {
		os.Exit(2)
	}
	switch os.Args[1] {
	case "sleep":
		for {
			time.Sleep(time.Hour)
		}
	case "export":
		file, err := os.Open("/var/lib/kubestasis/decision.jsonl")
		if err != nil {
			os.Exit(1)
		}
		n, err := io.Copy(os.Stdout, file)
		if file.Close() != nil || err != nil || n == 0 {
			os.Exit(1)
		}
	default:
		os.Exit(2)
	}
}
