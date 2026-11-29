package main

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/url"
	"os"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

var errNotFound = errors.New("note not found")

type noteStore interface {
	Ping(context.Context) error
	List(context.Context) ([]Note, error)
	Create(context.Context, Note) (int64, error)
	Get(context.Context, int64) (Note, error)
}

type postgresStore struct {
	pool  *pgxpool.Pool
	mu    sync.Mutex
	ready bool
}

func envOr(name, fallback string) string {
	if value := os.Getenv(name); value != "" {
		return value
	}
	return fallback
}

func databaseURL() (string, error) {
	if value := os.Getenv("DATABASE_URL"); value != "" {
		return value, nil
	}
	password := os.Getenv("DB_PASSWORD")
	if file := os.Getenv("DB_PASSWORD_FILE"); file != "" {
		data, err := os.ReadFile(file)
		if err != nil {
			return "", fmt.Errorf("read database password file: %w", err)
		}
		password = strings.TrimRight(string(data), "\r\n")
	}
	if password == "" {
		return "", errors.New("DB_PASSWORD or DB_PASSWORD_FILE is required")
	}
	u := url.URL{
		Scheme: "postgres",
		User:   url.UserPassword(envOr("DB_USER", "notes"), password),
		Host:   net.JoinHostPort(envOr("DB_HOST", "db"), envOr("DB_PORT", "5432")),
		Path:   "/" + envOr("DB_NAME", "notes"),
	}
	return u.String(), nil
}

func newPostgresStore(ctx context.Context) (*postgresStore, error) {
	dsn, err := databaseURL()
	if err != nil {
		return nil, err
	}
	cfg, err := pgxpool.ParseConfig(dsn)
	if err != nil {
		return nil, errors.New("invalid database connection configuration")
	}
	cfg.MaxConns = 10
	cfg.ConnConfig.ConnectTimeout = 2 * time.Second
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		return nil, errors.New("could not create database connection pool")
	}
	return &postgresStore{pool: pool}, nil
}

func (s *postgresStore) Ping(ctx context.Context) error { return s.pool.Ping(ctx) }

func (s *postgresStore) ensureSchema(ctx context.Context) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.ready {
		return nil
	}
	_, err := s.pool.Exec(ctx, `CREATE TABLE IF NOT EXISTS notes (
		id BIGSERIAL PRIMARY KEY,
		title TEXT NOT NULL,
		body TEXT NOT NULL DEFAULT ''
	)`)
	if err == nil {
		s.ready = true
	}
	return err
}

func (s *postgresStore) List(ctx context.Context) ([]Note, error) {
	if err := s.ensureSchema(ctx); err != nil {
		return nil, err
	}
	rows, err := s.pool.Query(ctx, "SELECT id, title, body FROM notes ORDER BY id")
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	notes := make([]Note, 0)
	for rows.Next() {
		var n Note
		if err := rows.Scan(&n.ID, &n.Title, &n.Body); err != nil {
			return nil, err
		}
		notes = append(notes, n)
	}
	return notes, rows.Err()
}

func (s *postgresStore) Create(ctx context.Context, n Note) (int64, error) {
	if err := s.ensureSchema(ctx); err != nil {
		return 0, err
	}
	var id int64
	err := s.pool.QueryRow(ctx, "INSERT INTO notes (title, body) VALUES ($1, $2) RETURNING id", n.Title, n.Body).Scan(&id)
	return id, err
}

func (s *postgresStore) Get(ctx context.Context, id int64) (Note, error) {
	if err := s.ensureSchema(ctx); err != nil {
		return Note{}, err
	}
	var n Note
	err := s.pool.QueryRow(ctx, "SELECT id, title, body FROM notes WHERE id = $1", id).Scan(&n.ID, &n.Title, &n.Body)
	if errors.Is(err, pgx.ErrNoRows) {
		return Note{}, errNotFound
	}
	return n, err
}
