// Usage: node scripts/deploy_group.mjs <groupIdHex> <lamports> <maxMembers> <rulesHash>
// Creates the group on the cluster and records the rules hash on-chain (Memo program).
// Needs only `yarn install` (@solana/web3.js): no Anchor build, no ts-node.
//
// Settings (environment):
//   ANCHOR_PROVIDER_URL  RPC URL, default https://api.devnet.solana.com
//   ANCHOR_WALLET        path to a wallet keypair file, default ~/.config/solana/id.json
//   SOLANA_KEYPAIR_JSON  the wallet as a JSON array of 64 numbers (use this on Render
//                        instead of a file; it wins over ANCHOR_WALLET)
//   STOKVEL_PROGRAM_ID   default 2j75oQcmygUWj69thzMoF7yDwjmsmN5tnYVhCnGBH57h
// Prints one JSON line: {"signature","group_pda","memo_signature"}
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import web3 from "@solana/web3.js";

const { Connection, Keypair, PublicKey, SystemProgram, Transaction, TransactionInstruction,
  sendAndConfirmTransaction } = web3;

const MEMO = new PublicKey("MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr");
const PROGRAM = new PublicKey(process.env.STOKVEL_PROGRAM_ID || "2j75oQcmygUWj69thzMoF7yDwjmsmN5tnYVhCnGBH57h");

function fail(message) {
  console.error(message);
  process.exit(1);
}

function loadWallet() {
  let raw = process.env.SOLANA_KEYPAIR_JSON;
  if (!raw) {
    const path = (process.env.ANCHOR_WALLET || "~/.config/solana/id.json").replace(/^~/, homedir());
    try { raw = readFileSync(path, "utf8"); }
    catch { fail(`No wallet found at ${path}. Set SOLANA_KEYPAIR_JSON (or ANCHOR_WALLET) to a funded devnet wallet.`); }
  }
  try { return Keypair.fromSecretKey(Uint8Array.from(JSON.parse(raw))); }
  catch { fail("The wallet is not valid: it must be a JSON array of 64 numbers (a Solana keypair file)."); }
}

function u64(value) {
  const b = Buffer.alloc(8);
  b.writeBigUInt64LE(BigInt(value));
  return b;
}

async function main() {
  const [idHex, lamports, maxMembers, rulesHash] = process.argv.slice(2);
  if (!rulesHash) fail("usage: deploy_group.mjs <idHex> <lamports> <max> <hash>");

  const url = process.env.ANCHOR_PROVIDER_URL || "https://api.devnet.solana.com";
  const connection = new Connection(url, "confirmed");
  const wallet = loadWallet();
  const creator = wallet.publicKey;

  const program = await connection.getAccountInfo(PROGRAM);
  if (!program || !program.executable) {
    fail(`The stokvel program ${PROGRAM.toBase58()} is not deployed on ${url}. ` +
      "Deploy it once with `anchor deploy --provider.cluster devnet` (see the README), then try again.");
  }
  const balance = await connection.getBalance(creator);
  if (balance < 20_000_000) {
    fail(`The deploy wallet ${creator.toBase58()} has only ${balance / 1e9} SOL on devnet. ` +
      `Fund it (solana airdrop 2 ${creator.toBase58()} --url devnet, or https://faucet.solana.com) and try again.`);
  }

  const groupId = BigInt("0x" + idHex);
  const [groupPda] = PublicKey.findProgramAddressSync(
    [Buffer.from("group"), creator.toBuffer(), u64(groupId)],
    PROGRAM
  );

  // Anchor instruction layout: 8-byte discriminator, then the arguments.
  const discriminator = createHash("sha256").update("global:create_group").digest().subarray(0, 8);
  const data = Buffer.concat([discriminator, u64(groupId), u64(lamports), Buffer.from([Number(maxMembers)])]);
  const createIx = new TransactionInstruction({
    programId: PROGRAM,
    keys: [
      { pubkey: creator, isSigner: true, isWritable: true },
      { pubkey: groupPda, isSigner: false, isWritable: true },
      { pubkey: SystemProgram.programId, isSigner: false, isWritable: false },
    ],
    data,
  });
  const signature = await sendAndConfirmTransaction(connection, new Transaction().add(createIx), [wallet]);

  const memoIx = new TransactionInstruction({
    programId: MEMO,
    keys: [],
    data: Buffer.from(`stokvel:${idHex}:${rulesHash}`),
  });
  const memoSignature = await sendAndConfirmTransaction(connection, new Transaction().add(memoIx), [wallet]);

  console.log(JSON.stringify({ signature, group_pda: groupPda.toBase58(), memo_signature: memoSignature }));
}

main().catch((e) => fail(String(e && e.message ? e.message : e)));
