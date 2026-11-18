'use strict';

var express = require('express');
var body = require('express-validator').body;
var validate = require('../middleware/validate');
var projects = require('../controllers/projects');

var router = express.Router();

var projectRules = [
  body('name').isString().trim().isLength({ min: 1, max: 120 }),
  body('budget').optional({ nullable: true }).isDecimal()
];

router.get('/', projects.list);
router.post('/', projectRules, validate, projects.create);

router.route('/:id')
  .get(projects.show)
  .put(projectRules, validate, projects.update)
  .delete(projects.remove);

module.exports = router;
