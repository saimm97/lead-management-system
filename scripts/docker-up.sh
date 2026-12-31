#!/usr/bin/env bash
# Start the full LeadPro stack in Docker and show what is healthy.
set -uo pipefail
cd "$(dirname "$0")/.."

echo "==> 1. Checking Docker is running..."
if ! docker info >/dev/null 2>/tmp/leadpro-docker-err.txt; then
  echo "   Docker CLI cannot reach the Docker engine. Real error:"
  cat /tmp/leadpro-docker-err.txt
  echo "   Current context:"; docker context ls
  exit 1
fi

echo "==> 2. Checking ports 3000, 8000, 5433, 6379 are free..."
BUSY=0
for p in 3000 8000 5433 6379; do
  OWN=$(docker ps -q --filter "label=com.docker.compose.project=lead-management-engine" --filter "publish=$p")
  OTHER_CT=$(docker ps --filter "publish=$p" --format '{{.Names}}' | grep -v '^lead-management-engine' || true)
  if [ -n "$OTHER_CT" ]; then
    echo "   Port $p is used by another Docker container: $OTHER_CT"
    echo "   Stop it with: docker stop $OTHER_CT"
    BUSY=1
  fi
  if lsof -nP -iTCP:$p -sTCP:LISTEN 2>/dev/null | grep -v -i 'com.docke' | grep -q LISTEN; then
    echo "   Port $p is used by a program on your Mac:"
    lsof -nP -iTCP:$p -sTCP:LISTEN | grep -v -i 'com.docke'
    BUSY=1
  fi
done
if [ "$BUSY" = 1 ]; then
  echo "   Stop those programs first (e.g. 'brew services stop redis' or 'brew services stop postgresql')."
  echo "   For a local uvicorn/yarn dev from start.sh: press Ctrl+C in that terminal."
  exit 1
fi

echo "==> 3. Stopping old containers..."
docker compose down --remove-orphans

echo "==> 4. Building and starting everything (first time takes a few minutes)..."
docker compose up -d --build --renew-anon-volumes || { echo "Build/start failed. See the error above."; exit 1; }

echo "==> 5. Waiting 40 seconds for services to come up..."
sleep 40

echo "==> 6. Status:"
docker compose ps -a

echo "==> 7. Health checks:"
curl -s -o /dev/null -w "   Backend  http://localhost:8000/api/health -> %{http_code}\n" http://localhost:8000/api/health
curl -s -o /dev/null -w "   Frontend http://localhost:3000           -> %{http_code}\n" http://localhost:3000

echo "==> 8. Last log lines of each service:"
for s in postgres redis backend celery frontend; do
  echo "------ $s ------"
  docker compose logs --tail=15 "$s"
done

echo ""
echo "If backend and frontend show 200 above, open http://localhost:3000"
