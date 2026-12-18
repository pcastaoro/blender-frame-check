# Blender frame check

Render visual regression fixtures in Blender Cycles on CPU and compare RGB pixels against reference JPEGs. Reports the mean absolute error per channel, peak error, pixel equality, output SHA-256 and render time. A measured difference is a result, not a pass threshold.

## Fixture format

Use only trusted, standalone Blender files. Name the scenes and their matching JPEGs with zero-based numbers padded to two digits. Store the pairs in a tar.xz archive. Encrypt the archive using AES-256-GCM with a fresh 12-byte nonce and the associated data `input-v1`. The file contains the nonce followed by the ciphertext and 16-byte authentication tag. Supply the random 32-byte key as a base64-encoded Actions secret called `FIXTURE_KEY`.

## Local test

Install Python 3, Pillow, cryptography and Blender 5.2.2. With the key in the environment, run the command below in a disposable test environment.

```sh
python3 check.py input.bin result.bin --blender /opt/blender/blender --first 0 --count 8
```

The result contains a ZIP with generated images and metrics.json encrypted with the same format, an independent nonce and associated data `result-v1:0:8` for this range. Never reuse a nonce under the same key. Decryption takes place in the test environment. Disable untrusted workflows and remove the secret and test files after verification.

## Manual regression workflows

Use a temporary **draft** release tagged `regression-private` and trusted inputs only. The workflows require the owner to dispatch from main on standard public-repository runners. The Blender workflow expects `stage.bin` in the format above, and checks pairs of scenes. The other workflows test a compositor and encoder. No Actions caches or artifacts are used.

For timeline tests, encrypt a ZIP with associated data `timeline-v1` and split the ciphertext into sequential files `part-000.bin`, `part-001.bin`, etc. Supply `audio.m4a`, numbered images in `base/{i}.jpg`, optional `inset/{i}.jpg`, transparent `titles/{title}.png`, and `timeline.json`. The JSON contains size [width, height], integer fps, caption center [x, y], audio (lowercase SHA-256 of the AAC packets), and frames. Each frame has a title index, a SHA-256 string in sha256 for the composited BGR bytes and optionally a quad of four clockwise destination points starting at top left.

The Linux run reports raw frame differences and checks stream properties, decodability and AAC packet equality. Windows also expects an encrypted JSON object with title and artist (`tags.bin`, associated data `tags-v1`) and an encrypted ASCII lowercase SHA-256 without a newline (`digest.bin`, associated data `digest-v1`). It compares the final file byte for byte by digest after remuxing. The optional remux-only test accepts an earlier encrypted Windows report named `windows.bin` with its raw-frame checks. Timeline reports are encrypted ZIPs with associated data `timeline-result-v1` containing result.mp4 and metrics.json.

Use independent random nonces and a new secret for each test series. Do not publish the draft. Remove the secret and delete the draft once the checks finish.
