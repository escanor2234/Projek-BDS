// BioTrack MongoDB Initialization & Indexing Script
db = db.getSiblingDB("biotrack");

db.createCollection("observation_metadata");

// Point lookup by gbif_id (E2)
db.observation_metadata.createIndex({ gbif_id: 1 }, { unique: true, name: "idx_gbif_id_unique" });

// Filter taxonomy & year if stored for E3/E4 comparison
db.observation_metadata.createIndex({ event_year: 1, dataset_key: 1 }, { name: "idx_year_dataset" });

// Geospatial 2dsphere index for E5 spatial benchmark vs PostGIS GiST
db.observation_metadata.createIndex({ location: "2dsphere" }, { name: "idx_location_2dsphere" });

print("BioTrack MongoDB indexes created successfully.");
