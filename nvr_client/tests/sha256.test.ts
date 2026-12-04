import assert from "node:assert/strict"
import { createHash, randomBytes } from "node:crypto"
import { test } from "node:test"
import { sha256 } from "../src/lib/auth/sha256.ts"

const hex = (b: Uint8Array) => Buffer.from(b).toString("hex")
const enc = (s: string) => new TextEncoder().encode(s)

test("sha256 known vectors", () => {
  assert.equal(hex(sha256(enc(""))), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
  assert.equal(hex(sha256(enc("abc"))), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
  assert.equal(
    hex(sha256(enc("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"))),
    "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1",
  )
})

test("sha256 equals node:crypto for every length around the block edges", () => {
  for (let n = 0; n < 200; n++) {
    const data = randomBytes(n)
    assert.equal(hex(sha256(new Uint8Array(data))), createHash("sha256").update(data).digest("hex"), `length ${n}`)
  }
})

test("PKCE S256 challenge matches node:crypto base64url", () => {
  const verifier = randomBytes(48).toString("base64url")
  const b64url = Buffer.from(sha256(enc(verifier))).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "")
  assert.equal(b64url, createHash("sha256").update(verifier).digest("base64url"))
})
