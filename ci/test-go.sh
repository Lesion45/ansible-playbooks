#!/usr/bin/env sh
set -eu
cd backend
# Install the report tool without modifying go.mod/go.sum of the application.
go install github.com/jstemmer/go-junit-report/v2@v2.1.0
status=0
go test ./... -v -count=1 > test-output.txt 2>&1 || status=$?
cat test-output.txt
report_status=0
go-junit-report -set-exit-code < test-output.txt > junit.xml || report_status=$?
if [ "$status" -ne 0 ]; then exit "$status"; fi
exit "$report_status"
