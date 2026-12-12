// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

// Optional offline reference for replay-vader5. Only execute the pinned
// Space Station 5.0.3.10 codec and its two contract dependencies.
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const vm = require("node:vm");

function read(file, hash) {
    const data = fs.readFileSync(path.join(process.argv[2], file));
    if (crypto.createHash("sha256").update(data).digest("hex") !== hash)
        throw new Error("Unrecognized Space Station asset " + file);
    return data.toString("utf8");
}

const codec = read("vendor-gpa6-codec-D1Sn7-uz.js",
    "5b04bde4844cad039c329ff311ef4bd9047ab31d5a890c9dc26625a193032ec3");
const contract = read("vendor-gpa6-contract-D9yOWhKz.js",
    "7b2b0c4dca7067b9eba83dee5c59c57919a4697ae4074cf740958f577c2bc794");
const index = read("index-CxBzM9Iw.js",
    "14addd46cd44c393cb0ed18dd49fb57835a9c919ebaf6fd5cafc44aea3d3c627");
const factory = JSON.parse(index.match(/oo=Uint8Array.from\((\[[0-9,]+\])\)/)[1]);
const head = contract.slice(contract.indexOf("const Lr=5"), contract.indexOf("function Tr("));
const body = codec.replace(/import\s*[\s\S]*?;\s*/g, "").replace(/export\s*\{[\s\S]*?\};?\s*$/, "");
const api = vm.runInNewContext(
    "const {V,ge}=(()=>{" + head + "return {V:Lr,ge:St}})();" + body +
    ";({decode:pi,encode:Ui,convert:mi})", {Uint8Array, DataView, TextEncoder, TextDecoder});

const mappings = JSON.parse(fs.readFileSync(0, "utf8")).map(hex => {
    const decoded = api.decode(new Uint8Array(Buffer.from(hex, "hex")));
    return Buffer.from(api.encode(api.convert(decoded, "1.10"))).toString("hex");
});
process.stdout.write(JSON.stringify({factory: Buffer.from(factory).toString("hex"), mappings}));
