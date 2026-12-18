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

The manual workflow runs only on the public repository owner's main branch with standard Ubuntu runners. It expects a temporary release tagged `test-input` containing the encrypted fixture. No caches or Actions artifacts are used.
