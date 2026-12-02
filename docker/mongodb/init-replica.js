const admin = db.getSiblingDB('admin');
assert(admin.auth(process.env.MONGO_INITDB_ROOT_USERNAME, process.env.MONGO_INITDB_ROOT_PASSWORD));

const config = {
  _id: 'rs0',
  members: [
    { _id: 0, host: 'mongodb:27017', priority: 2 },
    { _id: 1, host: 'mongodb-2:27017' },
    { _id: 2, host: 'mongodb-3:27017' },
  ],
};

try {
  const current = admin.runCommand({ replSetGetConfig: 1 }).config;
  assert.strictEqual(config._id, current._id);
  const hosts = members => members.map(member => member.host).sort().join(',');
  assert.strictEqual(hosts(config.members), hosts(current.members));
} catch (error) {
  if (error.code !== 94) throw error; // NotYetInitialized
  assert.strictEqual(admin.runCommand({ replSetInitiate: config }).ok, 1);
}
