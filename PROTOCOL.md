# iDrop Nearby protocol (v1)

How iDrop devices find each other and send files. Computers implement it in [`nearby.py`](nearby.py) and [`idrop.py`](idrop.py). The Android app implements it in `android/src/com/idrop/companion/` (`Beacon`, `PeerServer`, `PeerClient`). [`tests/test_android_interop.py`](tests/test_android_interop.py) checks that the two implementations work with each other.

## 1. Discovery: UDP port 8766

Every 2 seconds, each visible device broadcasts this to `255.255.255.255` and its subnet broadcast address:

```json
{"app": "idrop", "v": 1, "id": "3f9c0a7e12b4d5e6", "name": "Sam's Pixel", "kind": "phone", "port": 8765}
```

- `id` is a random ID that stays the same for that device. `kind` is `"phone"` or `"computer"`. `port` is the device's HTTP port.
- The sender's IP address comes from the packet's source address.
- When a device hears a new peer, it answers straight away with its own beacon, sent directly to that peer, so both sides find each other within a second.
- A device that hasn't been heard from for 7 seconds is forgotten.
- On shutdown a device sends `{"app": "idrop", "v": 1, "id": "...", "bye": true}`.

## 2. Asking: HTTP on the device's port

```
POST /ask      {"from": "Dad's laptop", "fromId": "...", "items": [{"name": "photo.jpg", "size": 123456}, ...]}
  200 {"ticket": "..."}        the receiver now asks its user
  403 {"error": "not accepting"}   hidden, or the app isn't open
  429 {"error": "busy"}        a request from this device is already waiting, or more than 6 in a minute
  400                          malformed (1-1000 items)

GET /ask/<ticket>              only the device that asked may poll (checked by IP)
  200 {"state": "pending"}
  200 {"state": "accepted", "key": "..."}
  200 {"state": "declined"} | {"state": "expired"}   (no answer within 60 s)
  404 unknown ticket / different device
```

## 3. Sending files

For each file, in any order:

```
POST /upload?k=<key>
X-Filename: <URL-encoded file name>
Content-Type: <mime type>
Content-Length: <bytes>             required
<file bytes>

  200 {"saved": "photo (1).jpg", "bytes": 123456}
  403 the key is wrong, expired (30 minutes), or already used for as many files as were asked for
  500/507 the receiver couldn't save it (the key is refunded, so the file can be retried)
```

The receiver cleans up file names, never overwrites an existing file, and keeps the key valid for exactly as many uploads as there were `items`.

## 4. Guests: iPhones and browsers, through a computer

Web pages can't send UDP broadcasts or accept connections, so a computer can **stand in** for the browsers that have its page open with Nearby turned on:

- **The computer announces each guest as its own device.** It sends `{"app": "idrop", "v": 1, "id": "g<16 hex>", "name": "Sam's iPhone", "kind": "phone", "port": <computer's port>, "via": "<computer id>"}`. The guest's `id` is derived from the page's random ID, so it stays the same across reconnects. A guest that stops checking in for 12 seconds is dropped.
- **Asks name their target.** Every ask includes `"to": "<target device id>"`. A computer that gets an ask for one of its guests shows the prompt on that guest's page. A missing `"to"`, or the computer's own ID, means the computer itself.
- **Guest pages use the computer's link code to talk to it:**
  - `GET /api/nearby?g=<page id>&n=<name>`: check in. Returns nearby devices, waiting requests and send status.
  - `POST /api/nearby/answer`: Accept or Decline a request.
  - `POST /api/relay/upload?job=…`: stage the files to send.
  - `POST /api/relay/send {"job", "to"}`: the computer runs steps 2–3 on the guest's behalf.
- **Files received for a guest** are offered only on that guest's page (`/api/shared?g=<page id>`), marked with who sent them.

## 5. Computers only: the web page

Computers answer **https and http on the same port**: a TLS handshake gets https with the computer's own certificate (see `tlscert.py`), and anything else gets plain http. Nearby traffic between devices uses http. Computers also serve the phone web page and a link-code API (`/<code>`, `/upload?k=<code>`, `/api/shared`, `/dl/<id>`), so browsers and iPhones can use iDrop without installing anything. Ten wrong codes in 10 minutes block that IP address for 10 minutes.
