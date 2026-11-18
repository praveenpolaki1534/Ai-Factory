'use strict';

var path = require('path');

module.exports = {
  development: {
    client: 'sqlite3',
    connection: { filename: process.env.DB_FILE || path.join(__dirname, 'data', 'dev.sqlite3') },
    useNullAsDefault: true,
    migrations: { directory: './migrations' }
  },
  test: {
    client: 'sqlite3',
    connection: { filename: ':memory:' },
    useNullAsDefault: true,
    migrations: { directory: './migrations' }
  }
};
