/** Self-check the V186 member-filter persistence helpers.
 *  Run: node --experimental-strip-types frontend/utils/memberFilter.check.ts */
import assert from "node:assert/strict";
import {
  NETWORK_FILTER_ALL,
  networkFilterStorageKey,
  readNetworkFilter,
  resolveNetworkFilter,
  writeNetworkFilter,
} from "./memberFilter.ts";

function memoryStorage() {
  const data = new Map<string, string>();
  return {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    removeItem: (k: string) => void data.delete(k),
  };
}

const storage = memoryStorage();
// Per backend origin: two tenants keep their own selection.
assert.notEqual(networkFilterStorageKey("a"), networkFilterStorageKey("b"));
assert.equal(readNetworkFilter("a", storage), NETWORK_FILTER_ALL);

writeNetworkFilter("a", "nwid_1", storage);
assert.equal(readNetworkFilter("a", storage), "nwid_1");
assert.equal(readNetworkFilter("b", storage), NETWORK_FILTER_ALL);

// "All networks" clears the key instead of storing a sentinel.
writeNetworkFilter("a", NETWORK_FILTER_ALL, storage);
assert.equal(storage.getItem(networkFilterStorageKey("a")), null);

// A stale or foreign id never reaches the select or the API.
assert.equal(resolveNetworkFilter("nwid_1", ["nwid_2"]), NETWORK_FILTER_ALL);
assert.equal(resolveNetworkFilter("nwid_1", ["nwid_1", "nwid_2"]), "nwid_1");
assert.equal(resolveNetworkFilter("", ["nwid_1"]), NETWORK_FILTER_ALL);

// Storage failure reads as the default instead of throwing.
const broken = {
  getItem: () => {
    throw new Error("denied");
  },
  setItem: () => {
    throw new Error("denied");
  },
  removeItem: () => {
    throw new Error("denied");
  },
};
assert.equal(readNetworkFilter("a", broken), NETWORK_FILTER_ALL);
assert.doesNotThrow(() => writeNetworkFilter("a", "nwid_1", broken));
