package main

import (
	"encoding/json"
	"io"
	"net/http"
	"os"
	"time"
)

func main() {
	client := http.Client{Timeout: 2 * time.Second}
	resp, err := client.Get("http://127.0.0.1:8000/health")
	if err != nil {
		os.Exit(1)
	}
	defer resp.Body.Close()
	var health struct {
		Status string `json:"status"`
		DB     bool   `json:"db"`
	}
	if resp.StatusCode != http.StatusOK || json.NewDecoder(io.LimitReader(resp.Body, 4096)).Decode(&health) != nil || !health.DB || health.Status != "ok" {
		os.Exit(1)
	}
}
