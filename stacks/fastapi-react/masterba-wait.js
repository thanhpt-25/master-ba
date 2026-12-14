#!/usr/bin/env node
// masterba-wait SECONDS HOST:PORT...: wait until every address accepts a TCP connection
// (the database, the started backend and frontend of an IT or ST step; spec 44 section 6.2).
'use strict';
const net = require('node:net');

const [seconds, ...targets] = process.argv.slice(2);
const deadline = Date.now() + Number(seconds) * 1000;

function open(target) {
  const at = target.lastIndexOf(':');
  return new Promise((resolve) => {
    const socket = net.connect(Number(target.slice(at + 1)), target.slice(0, at));
    socket.setTimeout(1000);
    socket.once('connect', () => { socket.destroy(); resolve(true); });
    socket.once('timeout', () => { socket.destroy(); resolve(false); });
    socket.once('error', () => resolve(false));
  });
}

(async () => {
  for (const target of targets) {
    while (!(await open(target))) {
      if (Date.now() > deadline) {
        console.error(`masterba-wait: ${target} did not answer within ${seconds} s`);
        process.exit(1);
      }
      await new Promise((r) => setTimeout(r, 500));
    }
  }
})();
