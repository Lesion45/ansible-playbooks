package main

import (
	"context"
	"errors"
	"log"
	"net/http"
	"os"
	"os/signal"
	"runtime"
	"syscall"
	"time"
)

var version = "local"

func main() {
	// An explicit CLI-only exercise; never exposed as an HTTP endpoint.
	if len(os.Args) == 2 && os.Args[1] == "memory-probe" {
		if os.Getenv("ENABLE_MEMORY_PROBE") != "1" {
			log.Fatal("memory-probe requires ENABLE_MEMORY_PROBE=1 and a container memory limit")
		}
		memoryProbe()
		return
	}
	if err := run(); err != nil {
		log.Printf("server failed: %v", err)
		os.Exit(1)
	}
}

func run() error {
	store, err := newPostgresStore(context.Background())
	if err != nil {
		return err
	}
	defer store.pool.Close()
	startupCtx, startupCancel := context.WithTimeout(context.Background(), 5*time.Second)
	err = store.ensureSchema(startupCtx)
	startupCancel()
	if err != nil {
		log.Println("database not ready at startup; health is degraded, schema will be retried on requests")
	}
	srv := &http.Server{
		Addr: ":8000", Handler: newHandler(store),
		ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second,
		WriteTimeout: 15 * time.Second, IdleTimeout: 60 * time.Second,
		MaxHeaderBytes: 1 << 16,
	}
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	defer stop()
	serverErr := make(chan error, 1)
	go func() {
		log.Println("notes-api listening on :8000")
		serverErr <- srv.ListenAndServe()
	}()
	select {
	case err := <-serverErr:
		if errors.Is(err, http.ErrServerClosed) {
			return nil
		}
		return err
	case <-ctx.Done():
		log.Println("SIGTERM received, shutting down gracefully...")
	}
	shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := srv.Shutdown(shutdownCtx); err != nil {
		_ = srv.Close()
		return err
	}
	log.Println("server stopped")
	return nil
}

func memoryProbe() {
	log.Println("diagnostic memory probe: run only in a container with --memory=64m --restart=no")
	var blocks [][]byte
	for {
		block := make([]byte, 8<<20)
		for i := range block {
			block[i] = 1
		}
		blocks = append(blocks, block)
		log.Printf("allocated %d MiB", len(blocks)*8)
		time.Sleep(100 * time.Millisecond)
		runtime.KeepAlive(blocks)
	}
}
