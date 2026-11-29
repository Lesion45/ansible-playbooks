package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

type fakeStore struct {
	err     error
	notes   []Note
	created Note
}

func (s *fakeStore) Ping(context.Context) error                      { return s.err }
func (s *fakeStore) List(context.Context) ([]Note, error)            { return s.notes, s.err }
func (s *fakeStore) Create(_ context.Context, n Note) (int64, error) { s.created = n; return 42, s.err }
func (s *fakeStore) Get(_ context.Context, id int64) (Note, error) {
	if s.err != nil {
		return Note{}, s.err
	}
	for _, n := range s.notes {
		if n.ID == id {
			return n, nil
		}
	}
	return Note{}, errNotFound
}

func request(store *fakeStore, method, path, body string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, path, strings.NewReader(body))
	req.Header.Set("Content-Type", "application/json")
	rec := httptest.NewRecorder()
	newHandler(store).ServeHTTP(rec, req)
	return rec
}

func TestHealthReadiness(t *testing.T) {
	for _, tt := range []struct {
		name string
		err  error
		code int
		db   bool
	}{
		{"ready", nil, 200, true}, {"database unavailable", errors.New("offline"), 503, false},
	} {
		t.Run(tt.name, func(t *testing.T) {
			rec := request(&fakeStore{err: tt.err}, "GET", "/health", "")
			if rec.Code != tt.code {
				t.Fatalf("status=%d, want %d", rec.Code, tt.code)
			}
			var value struct {
				DB bool `json:"db"`
			}
			if err := json.Unmarshal(rec.Body.Bytes(), &value); err != nil || value.DB != tt.db {
				t.Fatalf("body=%s", rec.Body.String())
			}
		})
	}
}

func TestCreateNote(t *testing.T) {
	store := &fakeStore{}
	rec := request(store, "POST", "/api/notes", `{"title":"  First  ","body":"Hello"}`)
	if rec.Code != http.StatusCreated || rec.Header().Get("Location") != "/api/notes/42" {
		t.Fatalf("response=%d %s", rec.Code, rec.Body.String())
	}
	if store.created.Title != "First" || store.created.Body != "Hello" {
		t.Fatalf("stored=%+v", store.created)
	}
}

func TestInvalidNotes(t *testing.T) {
	for _, body := range []string{
		`{`, `null`, `{"title":" "}`, `{"title":"one","extra":true}`,
		`{"title":"one"}{"title":"two"}`, `{"title":"` + strings.Repeat("я", 201) + `"}`,
	} {
		rec := request(&fakeStore{}, "POST", "/api/notes", body)
		if rec.Code != 400 {
			t.Fatalf("body %.80q returned %d", body, rec.Code)
		}
	}
}

func TestOversizedBody(t *testing.T) {
	rec := request(&fakeStore{}, "POST", "/api/notes", `{"title":"a","body":"`+strings.Repeat("x", 1<<20)+`"}`)
	if rec.Code != 413 {
		t.Fatalf("status=%d", rec.Code)
	}
}

func TestContentType(t *testing.T) {
	req := httptest.NewRequest("POST", "/api/notes", strings.NewReader(`{"title":"a"}`))
	rec := httptest.NewRecorder()
	newHandler(&fakeStore{}).ServeHTTP(rec, req)
	if rec.Code != 415 {
		t.Fatalf("status=%d", rec.Code)
	}
}

func TestListEmptyIsArray(t *testing.T) {
	rec := request(&fakeStore{}, "GET", "/api/notes", "")
	if rec.Code != 200 || strings.TrimSpace(rec.Body.String()) != "[]" {
		t.Fatalf("response=%d %s", rec.Code, rec.Body.String())
	}
}

func TestGetNote(t *testing.T) {
	store := &fakeStore{notes: []Note{{ID: 42, Title: "First", Body: "Hello"}}}
	for _, tt := range []struct {
		path string
		code int
	}{
		{"/api/notes/42", 200}, {"/api/notes/1", 404}, {"/api/notes/zero", 400}, {"/api/notes/0", 400},
	} {
		if rec := request(store, "GET", tt.path, ""); rec.Code != tt.code {
			t.Errorf("%s: status=%d want %d", tt.path, rec.Code, tt.code)
		}
	}
}

func TestDatabaseErrorsAreUnavailable(t *testing.T) {
	for _, tt := range []struct{ method, path, body string }{
		{"GET", "/api/notes", ""}, {"GET", "/api/notes/1", ""}, {"POST", "/api/notes", `{"title":"a"}`},
	} {
		rec := request(&fakeStore{err: errors.New("secret internal error")}, tt.method, tt.path, tt.body)
		if rec.Code != 503 || strings.Contains(rec.Body.String(), "secret") {
			t.Fatalf("response=%d %s", rec.Code, rec.Body.String())
		}
	}
}

func TestDatabasePasswordIsURLEncoded(t *testing.T) {
	t.Setenv("DATABASE_URL", "")
	t.Setenv("DB_PASSWORD_FILE", "")
	t.Setenv("DB_PASSWORD", "a@b:/?#%")
	dsn, err := databaseURL()
	if err != nil || !strings.Contains(dsn, "a%40b%3A%2F%3F%23%25") {
		t.Fatalf("password URL escaping failed: %v", err)
	}
}
