'use strict';

var validationResult = require('express-validator').validationResult;

// Runs after the express-validator chains of a route: the first failing request stops here.
module.exports = function validate(req, res, next) {
  var errors = validationResult(req);
  if (!errors.isEmpty()) {
    return res.status(422).json({ errors: errors.array() });
  }
  next();
};
