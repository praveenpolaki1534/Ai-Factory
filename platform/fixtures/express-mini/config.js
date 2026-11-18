'use strict';

module.exports = {
  port: parseInt(process.env.PORT || '3000', 10),
  jwtSecret: process.env.JWT_SECRET || 'aifp_test_dev_secret',
  tokenLifetime: '1h',
  bcryptRounds: parseInt(process.env.BCRYPT_ROUNDS || '10', 10)
};
