'use strict';

exports.up = function (knex) {
  return knex.schema.createTable('users', function (table) {
    table.increments('id');
    table.string('email', 191).notNullable().unique();
    table.string('name', 80).notNullable();
    table.string('password_hash').notNullable();
    table.enu('role', ['member', 'admin']).notNullable().defaultTo('member');
    table.timestamps(true, true);
  });
};

exports.down = function (knex) {
  return knex.schema.dropTable('users');
};
