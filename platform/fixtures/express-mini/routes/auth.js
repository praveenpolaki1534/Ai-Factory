'use strict';

var express = require('express');
var body = require('express-validator').body;
var validate = require('../middleware/validate');
var requireAuth = require('../middleware/auth').requireAuth;
var accounts = require('../controllers/accounts');

var router = express.Router();

var registerRules = [
  body('email').isEmail().normalizeEmail(),
  body('password').isLength({ min: 8 }),
  body('name').trim().notEmpty().isLength({ max: 80 })
];

router.post('/register', registerRules, validate, accounts.register);
router.post('/login', [body('email').isEmail(), body('password').notEmpty()], validate, accounts.login);
router.get('/me', requireAuth, accounts.me);

module.exports = router;
