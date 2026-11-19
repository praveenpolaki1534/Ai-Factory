'use strict';

// PostgreSQL through the pure-JavaScript pg driver: nothing native to build on install.
function settings() {
  return {
    client: 'pg',
    connection: process.env.DATABASE_URL || 'postgres://localhost:5432/express_mini',
    migrations: { directory: './migrations' }
  };
}

module.exports = {
  development: settings(),
  test: settings(),
  production: settings()
};
