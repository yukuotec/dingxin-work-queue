# JWT Token Sharing Service

Simple HTTP-based service for sharing JWT tokens between machines.

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                     Machine A (Token Server)                     │
│  ┌──────────────┐                                               │
│  │ Token Server │ ◄─── POST /tokens  (register new token)       │
│  │   (FastAPI)  │ ◄─── GET  /tokens  (fetch current token)      │
│  │   Port 8555  │ ◄─── GET  /health  (health check)             │
│  └──────┬───────┘                                               │
│         │                                                       │
│         ▼                                                       │
│  ┌──────────────┐                                               │
│  │ tokens.json  │  (persistent storage)                         │
│  └──────────────┘                                               │
└─────────────────────────────────────────────────────────────────┘
         ▲                      ▲
         │ HTTP Poll (~5 min)   │ HTTP Poll (~5 min)
         │                      │
┌────────┴────────┐    ┌────────┴────────┐
│   Machine B     │    │   Machine C     │
│  (cargo-lens)   │    │  (freight-ts)   │
│                 │    │                 │
│ ┌─────────────┐ │    │ ┌─────────────┐ │
│ │Token Client │ │    │ │Token Client │ │
│ │  (polling)  │ │    │ │  (polling)  │ │
│ └─────────────┘ │    │ └─────────────┘ │
└─────────────────┘    └─────────────────┘
```

## Setup

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Start the Token Server (on Machine A)

Choose one machine to run the token server:

```bash
# Start on port 8555 (default)
python server/token_server.py

# Or specify a custom port
python server/token_server.py --port 8555 --host 0.0.0.0
```

The server will:
- Listen on `0.0.0.0:8555`
- Store tokens in `tokens.json` in the current directory

### 3. Configure Clients (on All Machines)

On each machine that needs token access:

```python
from client.token_client import init_token_client, get_jwt_token, register_token

# Initialize at application startup
# Replace with actual server IP
init_token_client("http://192.168.1.100:8555")

# Get current token (non-blocking, returns cached value)
token = get_jwt_token()

# Register a new token (when your app refreshes)
register_token(
    jwt_token="eyJhbGc...",
    device_id="my-machine-id",
    expires_at="2026-03-28T14:00:00Z",
)
```

## API Endpoints

### GET /health

Health check.

```bash
curl http://localhost:8555/health
```

Response:
```json
{
  "status": "healthy",
  "timestamp": "2026-03-28T10:00:00",
  "token_age_hours": 1.5
}
```

### GET /tokens

Get current active token.

```bash
curl http://localhost:8555/tokens
```

Response:
```json
{
  "status": "ok",
  "token": {
    "jwt_token": "eyJhbGc...",
    "device_id": "e70a7b83410bae47...",
    "expires_at": "2026-03-28T14:00:00Z",
    "source": "machine-a"
  },
  "updated_at": "2026-03-28T12:00:00"
}
```

### POST /tokens

Register a new token.

```bash
curl -X POST http://localhost:8555/tokens \
  -H "Content-Type: application/json" \
  -d '{
    "jwt_token": "eyJhbGc...",
    "device_id": "my-device",
    "expires_at": "2026-03-28T14:00:00Z",
    "source": "machine-b"
  }'
```

### DELETE /tokens

Delete the current token.

```bash
curl -X DELETE http://localhost:8555/tokens
```

## CLI Usage

The client includes a CLI for testing:

```bash
# Check server health
python client/token_client.py --server http://192.168.1.100:8555 --action health

# Get current token
python client/token_client.py --server http://192.168.1.100:8555 --action get

# Register a token
python client/token_client.py \
  --server http://192.168.1.100:8555 \
  --action register \
  --token "eyJhbGc..." \
  --device-id "my-machine"
```

## Integration Examples

### CargolensX (Python)

```python
# In your token manager or scraper initialization
from client.token_client import init_token_client, get_jwt_token, register_token

# Initialize at startup
TOKEN_SERVER_URL = "http://192.168.1.100:8555"
init_token_client(TOKEN_SERVER_URL)

# When starting up, try to get token from server
def get_or_refresh_token():
    token = get_jwt_token()
    if token:
        return token

    # No token from server, refresh locally
    new_token = refresh_token_locally()
    register_token(new_token, device_id="cargolensx-machine")
    return new_token
```

### Freight-Query-TS (Node.js)

You'll need a Node.js client. Here's a simple implementation:

```typescript
// token-client.ts
import axios from 'axios';
import * as fs from 'fs';

const TOKEN_SERVER_URL = 'http://192.168.1.100:8555';
const CACHE_FILE = './token_cache.json';

let cachedToken: any = null;

// Load cached token
function loadCache() {
  try {
    const data = JSON.parse(fs.readFileSync(CACHE_FILE, 'utf-8'));
    cachedToken = data.token;
  } catch (e) {
    // No cache
  }
}

// Fetch token from server
async function fetchToken() {
  try {
    const res = await axios.get(`${TOKEN_SERVER_URL}/tokens`);
    if (res.data.status === 'ok') {
      return res.data.token;
    }
  } catch (e) {
    console.error('Failed to fetch token:', e);
  }
  return null;
}

// Get current token
export async function getToken() {
  if (!cachedToken) {
    cachedToken = await fetchToken();
  }
  return cachedToken?.jwt_token || null;
}

// Register a new token
export async function registerToken(jwtToken: string, deviceId: string) {
  try {
    await axios.post(`${TOKEN_SERVER_URL}/tokens`, {
      jwt_token: jwtToken,
      device_id: deviceId,
      source: 'freight-query-ts',
    });
    cachedToken = { jwt_token: jwtToken, device_id: deviceId };
    fs.writeFileSync(CACHE_FILE, JSON.stringify({ token: cachedToken }));
    return true;
  } catch (e) {
    console.error('Failed to register token:', e);
    return false;
  }
}

// Initialize
loadCache();

// Poll every 5 minutes
setInterval(async () => {
  const remoteToken = await fetchToken();
  if (remoteToken && remoteToken.jwt_token !== cachedToken?.jwt_token) {
    console.log('Token updated from server');
    cachedToken = remoteToken;
    fs.writeFileSync(CACHE_FILE, JSON.stringify({ token: cachedToken }));
  }
}, 300000);
```

## Configuration

| Setting | Default | Description |
|---------|---------|-------------|
| Port | 8555 | Server listening port |
| Poll Interval | 300s | How often clients poll for updates |
| Cache File | `token_cache.json` | Local token cache location |

## Troubleshooting

**Server won't start:**
- Check if port 8555 is already in use
- Ensure you have the required dependencies installed

**Clients can't connect:**
- Verify the server URL is correct (use IP, not localhost for remote machines)
- Check firewall settings allow port 8555
- Ensure server is bound to `0.0.0.0` not `127.0.0.1`

**Tokens not syncing:**
- Check server logs for errors
- Verify `tokens.json` is being written
- Check client logs for polling errors
