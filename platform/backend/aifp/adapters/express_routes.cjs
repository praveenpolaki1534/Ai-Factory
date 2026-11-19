// The routes of an Express application as Express registered them (15 §5.2): the runtime
// listing the static extraction is checked against, as `php artisan route:list` is for Laravel.
//
// node express_routes.cjs <output.json>   (or: node -e "$(cat express_routes.cjs)" <output.json>)
//
// Every application `express()` creates while the project's entry module loads is recorded;
// `listen` binds nothing; the entry is package.json's "main", else the file "npm start" runs,
// else index.js, server.js or app.js. Each application's router stack is walked (Express 4:
// mounted routers' paths are read back from their layers' regular expressions and keys). The
// output is the listing format the platform reads: [{method, uri, name, action}].
'use strict';

const fs = require('fs');
const http = require('http');
const path = require('path');
const Module = require('module');

const output = process.argv[process.argv.length - 1];
const root = process.cwd();
const apps = [];

// Record every application as it is created.
const load = Module._load;
let wrapped = null;
Module._load = function (request, parent, isMain) {
  const exported = load.apply(this, arguments);
  if (request !== 'express' || typeof exported !== 'function') {
    return exported;
  }
  if (wrapped === null) {
    wrapped = function () {
      const app = exported.apply(this, arguments);
      apps.push(app);
      return app;
    };
    Object.assign(wrapped, exported);
  }
  return wrapped;
};

// A server that is asked to listen calls back without binding.
http.Server.prototype.listen = function () {
  const callback = [...arguments].find((a) => typeof a === 'function');
  if (callback) {
    setImmediate(callback);
  }
  return this;
};

function entry() {
  let pkg = {};
  try {
    pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'));
  } catch (e) {
    pkg = {};
  }
  const start = ((pkg.scripts || {}).start || '').match(/\bnode\s+([^\s;&|]+)/);
  const candidates = [pkg.main, start && start[1], 'index.js', 'server.js', 'app.js'];
  for (const candidate of candidates) {
    if (candidate && fs.existsSync(path.join(root, candidate))) {
      return path.join(root, candidate);
    }
  }
  throw new Error('no entry module (package.json main, npm start, index.js, server.js, app.js)');
}

function mountPath(layer) {
  if (!layer.regexp || layer.regexp.fast_slash) {
    return '';
  }
  let index = 0;
  let source = layer.regexp.source;
  // A parameter: (?:([^\/]+?)) or, with its slash, (?:\/([^/]+?)).
  source = source.replace(/\(\?:(\\\/)?\(\[\^\\?\/\]\+\?\)\)/g, (_, slash) => {
    const key = (layer.keys || [])[index++];
    return (slash ? '\\/' : '') + ':' + (key ? key.name : 'param');
  });
  source = source
    .replace(/^\^/, '')
    .replace(/\\\/\?\(\?=\\\/\|\$\)$/i, '')
    .replace(/\$$/, '')
    .replace(/\\\//g, '/')
    .replace(/\\(.)/g, '$1');
  return source;
}

function join(prefix, part) {
  const joined = (prefix + '/' + part).replace(/\/+/g, '/').replace(/\/$/, '');
  return joined === '' ? '/' : joined;
}

function walk(stack, prefix, routes) {
  for (const layer of stack || []) {
    if (layer.route) {
      const paths = Array.isArray(layer.route.path) ? layer.route.path : [layer.route.path];
      const methods = Object.keys(layer.route.methods || {})
        .filter((m) => m !== '_all')
        .map((m) => m.toUpperCase());
      const handlers = (layer.route.stack || [])
        .map((l) => l.name)
        .filter((name) => name && name !== '<anonymous>');
      for (const p of paths) {
        if (typeof p !== 'string') {
          routes.push({ method: methods.join('|'), uri: String(p), name: null, action: 'regexp' });
          continue;
        }
        routes.push({
          method: methods.join('|') || 'ALL',
          uri: join(prefix, p).replace(/:(\w+)(\([^)]*\))?\??/g, '{$1}'),
          name: null,
          action: handlers[handlers.length - 1] || null,
        });
      }
    } else if (layer.handle && Array.isArray(layer.handle.stack)) {
      walk(layer.handle.stack, join(prefix, mountPath(layer)), routes);
    }
  }
}

function list() {
  const routes = [];
  const seen = new Set();
  for (const app of apps) {
    if (seen.has(app)) {
      continue;
    }
    seen.add(app);
    const router = app._router || app.router;
    walk(router && router.stack, '', routes);
  }
  fs.writeFileSync(output, JSON.stringify(routes));
  process.exit(0);
}

require(entry());
// Routes registered in the module's first turn are there now; give asynchronous setup a moment.
setTimeout(list, 500);
