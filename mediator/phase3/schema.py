"""
The tables each agency database gains in Phase 3, and the key catalogue.

Every agency kept its Part A register as it was: same table, same columns,
same rows, so Parts A and B run unchanged. The new tables sit around it and
point into it with REFERENCES clauses, so the entity information is spread
over several tables joined by foreign key to primary key:

    rto        vehicle_register <- registration_detail -> rto_office
                                <- ownership -> owner
                                <- hypothecation -> financer
    insurance  motor_policy <- policy_holding -> policyholder, agent
                            <- premium_receipt
                            <- claim -> surveyor
    police     theft_and_scrap_register .case_ref ~> fir -> police_station
               fir <- fir_vehicle ; fir <- fir_party -> person
               challan -> traffic_offence
    camera     anpr_read <- read_capture -> camera_unit -> gantry
               anpr_read <- read_alert
    mot        inspection -> test_centre ; inspection <- inspection_defect
               inspection <- certificate ; compliance_report (Part B sink)

The one link a REFERENCES clause cannot carry is case_ref -> fir.fir_no: the
register is a Part A table we do not rebuild. The node discovers it from the
data instead (an inclusion dependency), the way a profiler finds an
undeclared foreign key.

SQLite does not enforce foreign keys unless asked (PRAGMA foreign_keys), and
nothing here asks: the declarations are there to be discovered by the nodes
(PRAGMA foreign_key_list), which is what Phase 3's context discovery walks.
"""
from __future__ import annotations

import sqlite3
from typing import Dict, List, Tuple

# The Part A register of each source: Part A's GAV mapping uses only these.
LEGACY = {"rto": "vehicle_register", "insurance": "motor_policy",
          "police": "theft_and_scrap_register", "camera": "anpr_read", "mot": "compliance_report"}

DDL: Dict[str, List[Tuple[str, str]]] = {
    "rto": [
        ("rto_office", """
            CREATE TABLE rto_office (
                office_code   VARCHAR PRIMARY KEY,
                office_name   VARCHAR NOT NULL,
                city          VARCHAR,
                state         VARCHAR)"""),
        ("owner", """
            CREATE TABLE owner (
                owner_id          VARCHAR PRIMARY KEY,
                full_name         VARCHAR NOT NULL,
                relation_type     VARCHAR,
                relative_name     VARCHAR,
                date_of_birth     DATE,
                gender            VARCHAR,
                mobile_no         VARCHAR,
                email             VARCHAR,
                permanent_address VARCHAR)"""),
        ("ownership", """
            CREATE TABLE ownership (
                ownership_id      INTEGER PRIMARY KEY,
                registration_mark VARCHAR NOT NULL REFERENCES vehicle_register(registration_mark),
                owner_id          VARCHAR NOT NULL REFERENCES owner(owner_id),
                owner_serial      INTEGER NOT NULL,
                owned_from        DATE,
                owned_until       DATE,
                transfer_reason   VARCHAR)"""),
        ("registration_detail", """
            CREATE TABLE registration_detail (
                registration_mark VARCHAR PRIMARY KEY REFERENCES vehicle_register(registration_mark),
                office_code       VARCHAR REFERENCES rto_office(office_code),
                rc_status         VARCHAR,
                rc_valid_upto     DATE,
                engine_no         VARCHAR,
                mfg_year          INTEGER,
                cubic_capacity    INTEGER,
                seating_capacity  INTEGER)"""),
        ("financer", """
            CREATE TABLE financer (
                financer_id   VARCHAR PRIMARY KEY,
                financer_name VARCHAR NOT NULL,
                branch_city   VARCHAR)"""),
        ("hypothecation", """
            CREATE TABLE hypothecation (
                hypothecation_id  INTEGER PRIMARY KEY,
                registration_mark VARCHAR NOT NULL REFERENCES vehicle_register(registration_mark),
                financer_id       VARCHAR NOT NULL REFERENCES financer(financer_id),
                agreement_date    DATE,
                loan_amount       INTEGER,
                closed_on         DATE)"""),
    ],
    "insurance": [
        ("policyholder", """
            CREATE TABLE policyholder (
                holder_ref             VARCHAR PRIMARY KEY,
                holder_name            VARCHAR NOT NULL,
                date_of_birth          DATE,
                contact_no             VARCHAR,
                email_id               VARCHAR,
                correspondence_address VARCHAR)"""),
        ("agent", """
            CREATE TABLE agent (
                agent_code VARCHAR PRIMARY KEY,
                agent_name VARCHAR NOT NULL,
                branch     VARCHAR,
                licence_no VARCHAR)"""),
        ("policy_holding", """
            CREATE TABLE policy_holding (
                policy_ref  VARCHAR PRIMARY KEY REFERENCES motor_policy(policy_ref),
                holder_ref  VARCHAR NOT NULL REFERENCES policyholder(holder_ref),
                agent_code  VARCHAR REFERENCES agent(agent_code),
                sum_insured INTEGER,
                premium     INTEGER,
                nominee     VARCHAR)"""),
        ("premium_receipt", """
            CREATE TABLE premium_receipt (
                receipt_no VARCHAR PRIMARY KEY,
                policy_ref VARCHAR NOT NULL REFERENCES motor_policy(policy_ref),
                paid_on    DATE,
                amount     INTEGER,
                pay_mode   VARCHAR)"""),
        ("surveyor", """
            CREATE TABLE surveyor (
                surveyor_code VARCHAR PRIMARY KEY,
                surveyor_name VARCHAR NOT NULL,
                licence_no    VARCHAR,
                city          VARCHAR)"""),
        ("claim", """
            CREATE TABLE claim (
                claim_no         VARCHAR PRIMARY KEY,
                policy_ref       VARCHAR NOT NULL REFERENCES motor_policy(policy_ref),
                surveyor_code    VARCHAR REFERENCES surveyor(surveyor_code),
                loss_date        DATE,
                intimated_on     DATE,
                loss_type        VARCHAR,
                loss_location    VARCHAR,
                police_report_no VARCHAR,
                estimate_amount  INTEGER,
                settled_amount   INTEGER,
                claim_status     VARCHAR,
                closed_on        DATE)"""),
    ],
    "police": [
        ("police_station", """
            CREATE TABLE police_station (
                ps_code  VARCHAR PRIMARY KEY,
                ps_name  VARCHAR NOT NULL,
                district VARCHAR,
                city     VARCHAR)"""),
        ("fir", """
            CREATE TABLE fir (
                fir_no           VARCHAR PRIMARY KEY,
                ps_code          VARCHAR REFERENCES police_station(ps_code),
                registered_at    DATETIME,
                occurred_at      DATETIME,
                occurrence_place VARCHAR,
                offence_head     VARCHAR,
                act_section      VARCHAR,
                case_status      VARCHAR,
                io_name          VARCHAR)"""),
        ("fir_vehicle", """
            CREATE TABLE fir_vehicle (
                fir_no       VARCHAR NOT NULL REFERENCES fir(fir_no),
                vehicle_no   VARCHAR NOT NULL,
                vehicle_role VARCHAR,
                vehicle_desc VARCHAR,
                PRIMARY KEY (fir_no, vehicle_no))"""),
        ("person", """
            CREATE TABLE person (
                person_id     VARCHAR PRIMARY KEY,
                person_name   VARCHAR NOT NULL,
                relative_name VARCHAR,
                age           INTEGER,
                phone         VARCHAR,
                residence     VARCHAR)"""),
        ("fir_party", """
            CREATE TABLE fir_party (
                fir_no     VARCHAR NOT NULL REFERENCES fir(fir_no),
                person_id  VARCHAR NOT NULL REFERENCES person(person_id),
                party_role VARCHAR NOT NULL,
                PRIMARY KEY (fir_no, person_id, party_role))"""),
        ("traffic_offence", """
            CREATE TABLE traffic_offence (
                offence_code   VARCHAR PRIMARY KEY,
                offence_desc   VARCHAR NOT NULL,
                mv_act_section VARCHAR,
                fine_inr       INTEGER)"""),
        ("challan", """
            CREATE TABLE challan (
                challan_no       VARCHAR PRIMARY KEY,
                vehicle_no       VARCHAR NOT NULL,
                offence_code     VARCHAR NOT NULL REFERENCES traffic_offence(offence_code),
                issued_at        DATETIME,
                place            VARCHAR,
                evidence_read_id INTEGER,
                issued_by        VARCHAR,
                fine_inr         INTEGER,
                challan_status   VARCHAR,
                paid_on          DATE)"""),
    ],
    "camera": [
        ("gantry", """
            CREATE TABLE gantry (
                gantry_code     VARCHAR PRIMARY KEY,
                gantry_name     VARCHAR NOT NULL UNIQUE,
                road            VARCHAR,
                city            VARCHAR,
                latitude        FLOAT,
                longitude       FLOAT,
                speed_limit_kmh INTEGER)"""),
        ("camera_unit", """
            CREATE TABLE camera_unit (
                camera_code     VARCHAR PRIMARY KEY,
                gantry_code     VARCHAR NOT NULL REFERENCES gantry(gantry_code),
                facing          VARCHAR,
                lane_count      INTEGER,
                commissioned_on DATE,
                unit_model      VARCHAR)"""),
        ("read_capture", """
            CREATE TABLE read_capture (
                read_id            INTEGER PRIMARY KEY REFERENCES anpr_read(read_id),
                camera_code        VARCHAR NOT NULL REFERENCES camera_unit(camera_code),
                lane               INTEGER,
                measured_speed_kmh INTEGER,
                direction          VARCHAR)"""),
        ("read_alert", """
            CREATE TABLE read_alert (
                alert_id       VARCHAR PRIMARY KEY,
                read_id        INTEGER NOT NULL REFERENCES anpr_read(read_id),
                alert_kind     VARCHAR NOT NULL,
                alert_detail   VARCHAR,
                raised_at      DATETIME,
                forwarded_ref  VARCHAR)"""),
    ],
    "mot": [
        ("test_centre", """
            CREATE TABLE test_centre (
                centre_code      VARCHAR PRIMARY KEY,
                centre_name      VARCHAR NOT NULL,
                centre_kind      VARCHAR,
                city             VARCHAR,
                accreditation_no VARCHAR)"""),
        ("inspection", """
            CREATE TABLE inspection (
                inspection_no   VARCHAR PRIMARY KEY,
                subject_vehicle VARCHAR NOT NULL,
                centre_code     VARCHAR NOT NULL REFERENCES test_centre(centre_code),
                inspected_on    DATE,
                inspection_kind VARCHAR,
                outcome         VARCHAR,
                odometer_km     INTEGER,
                inspector       VARCHAR)"""),
        ("inspection_defect", """
            CREATE TABLE inspection_defect (
                defect_id     INTEGER PRIMARY KEY,
                inspection_no VARCHAR NOT NULL REFERENCES inspection(inspection_no),
                defect_code   VARCHAR,
                defect_text   VARCHAR,
                severity      VARCHAR)"""),
        ("certificate", """
            CREATE TABLE certificate (
                certificate_no   VARCHAR PRIMARY KEY,
                inspection_no    VARCHAR NOT NULL REFERENCES inspection(inspection_no),
                certificate_kind VARCHAR,
                valid_from       DATE,
                valid_until      DATE)"""),
    ],
}


def plate_key_sql(column: str) -> str:
    """SQL for a plate with spaces and hyphens removed, upper case.

    Built-in functions only, so an index on this expression works in any
    SQLite tool -- DB Browser, the sqlite3 shell, a teammate's Python. A
    custom function in an index would make the table unwritable everywhere
    that function is not registered.
    """
    return f"UPPER(REPLACE(REPLACE({column}, ' ', ''), '-', ''))"


# Indexes: every foreign key column (the walk from a parent row to its
# children), and an expression index for every plate column, so a lookup by
# plate is a B-tree search however many million rows a node holds.
INDEXES: Dict[str, List[str]] = {
    "rto": [
        "CREATE INDEX p3_ix_vr_plate ON vehicle_register(" + plate_key_sql("registration_mark") + ")",
        "CREATE INDEX p3_ix_vr_holder ON vehicle_register(holder_name)",
        "CREATE INDEX p3_ix_own_mark ON ownership(registration_mark)",
        "CREATE INDEX p3_ix_own_owner ON ownership(owner_id)",
        "CREATE INDEX p3_ix_hyp_mark ON hypothecation(registration_mark)",
        "CREATE INDEX p3_ix_hyp_fin ON hypothecation(financer_id)",
        "CREATE INDEX p3_ix_rd_office ON registration_detail(office_code)",
        "CREATE INDEX p3_ix_owner_mobile ON owner(mobile_no)",
        "CREATE INDEX p3_ix_owner_name ON owner(full_name)",
    ],
    "insurance": [
        "CREATE INDEX p3_ix_mp_plate ON motor_policy(" + plate_key_sql("insured_vehicle_no") + ")",
        "CREATE INDEX p3_ix_mp_chassis ON motor_policy(chassis_no)",
        "CREATE INDEX p3_ix_ph_holder ON policy_holding(holder_ref)",
        "CREATE INDEX p3_ix_ph_agent ON policy_holding(agent_code)",
        "CREATE INDEX p3_ix_rc_policy ON premium_receipt(policy_ref)",
        "CREATE INDEX p3_ix_cl_policy ON claim(policy_ref)",
        "CREATE INDEX p3_ix_cl_surveyor ON claim(surveyor_code)",
        "CREATE INDEX p3_ix_cl_fir ON claim(police_report_no)",
        "CREATE INDEX p3_ix_pholder_name ON policyholder(holder_name)",
    ],
    "police": [
        "CREATE INDEX p3_ix_tsr_plate ON theft_and_scrap_register(" + plate_key_sql("plate_marking") + ")",
        "CREATE INDEX p3_ix_tsr_case ON theft_and_scrap_register(case_ref)",
        "CREATE INDEX p3_ix_fir_ps ON fir(ps_code)",
        "CREATE INDEX p3_ix_fv_plate ON fir_vehicle(" + plate_key_sql("vehicle_no") + ")",
        "CREATE INDEX p3_ix_fp_person ON fir_party(person_id)",
        "CREATE INDEX p3_ix_ch_plate ON challan(" + plate_key_sql("vehicle_no") + ")",
        "CREATE INDEX p3_ix_ch_offence ON challan(offence_code)",
        "CREATE INDEX p3_ix_ch_read ON challan(evidence_read_id)",
        "CREATE INDEX p3_ix_ch_status ON challan(challan_status)",
        "CREATE INDEX p3_ix_person_name ON person(person_name)",
    ],
    "camera": [
        "CREATE INDEX p3_ix_ar_plate ON anpr_read(" + plate_key_sql("observed_mark") + ")",
        "CREATE INDEX p3_ix_ar_gantry ON anpr_read(gantry_location)",
        "CREATE INDEX p3_ix_cu_gantry ON camera_unit(gantry_code)",
        "CREATE INDEX p3_ix_rcap_camera ON read_capture(camera_code)",
        "CREATE INDEX p3_ix_ra_read ON read_alert(read_id)",
        "CREATE INDEX p3_ix_ra_ref ON read_alert(forwarded_ref)",
    ],
    "mot": [
        "CREATE INDEX p3_ix_cr_plate ON compliance_report(" + plate_key_sql("subject_mark") + ")",
        "CREATE INDEX p3_ix_in_plate ON inspection(" + plate_key_sql("subject_vehicle") + ")",
        "CREATE INDEX p3_ix_in_centre ON inspection(centre_code)",
        "CREATE INDEX p3_ix_id_insp ON inspection_defect(inspection_no)",
        "CREATE INDEX p3_ix_ce_insp ON certificate(inspection_no)",
    ],
}

# ----------------------------------------------------------------------
# The key catalogue: which columns at which node hold a key that means the
# same thing in another database. This is the mediator's global knowledge
# (GAV: the mediator owns the mapping); it travels with every /context call
# so a node needs no configuration to say which of its values are plates.
# ----------------------------------------------------------------------
KEYMAP: Dict[str, Dict[str, List[List[str]]]] = {
    "rto": {
        "plate": [["vehicle_register", "registration_mark"], ["registration_detail", "registration_mark"],
                  ["ownership", "registration_mark"], ["hypothecation", "registration_mark"]],
        "chassis": [["vehicle_register", "frame_serial"]],
        "engine": [["registration_detail", "engine_no"]],
        "person": [["owner", "full_name"]],
        "phone": [["owner", "mobile_no"]],
        "email": [["owner", "email"]],
    },
    "insurance": {
        "plate": [["motor_policy", "insured_vehicle_no"]],
        "chassis": [["motor_policy", "chassis_no"]],
        "person": [["policyholder", "holder_name"]],
        "phone": [["policyholder", "contact_no"]],
        "email": [["policyholder", "email_id"]],
        "fir_ref": [["claim", "police_report_no"]],
        "policy": [["motor_policy", "policy_ref"]],
        "claim": [["claim", "claim_no"]],
    },
    "police": {
        "plate": [["theft_and_scrap_register", "plate_marking"], ["fir_vehicle", "vehicle_no"],
                  ["challan", "vehicle_no"]],
        "fir": [["fir", "fir_no"], ["theft_and_scrap_register", "case_ref"], ["fir_vehicle", "fir_no"],
                ["fir_party", "fir_no"]],
        "person": [["person", "person_name"]],
        "phone": [["person", "phone"]],
        "challan": [["challan", "challan_no"]],
        "read": [["challan", "evidence_read_id"]],
    },
    "camera": {
        "plate": [["anpr_read", "observed_mark"]],
        "read": [["anpr_read", "read_id"], ["read_capture", "read_id"], ["read_alert", "read_id"]],
        # one column, two kinds of key: an alert forwards either a challan or an FIR
        "challan": [["read_alert", "forwarded_ref"]],
        "fir": [["read_alert", "forwarded_ref"]],
    },
    "mot": {
        "plate": [["inspection", "subject_vehicle"], ["compliance_report", "subject_mark"]],
        "read": [["compliance_report", "triggering_read"]],
    },
    "web": {},
}


def create(con: sqlite3.Connection, source: str) -> List[str]:
    """Drop and re-create the Phase 3 tables of one database. Returns their names."""
    names = [t for t, _ in DDL.get(source, [])]
    cur = con.cursor()
    for name in reversed(names):
        cur.execute(f'DROP TABLE IF EXISTS "{name}"')
    for row in cur.execute("SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'p3_%'").fetchall():
        cur.execute(f'DROP INDEX IF EXISTS "{row[0]}"')
    for _name, sql in DDL.get(source, []):
        cur.execute(sql)
    con.commit()
    return names


def create_indexes(con: sqlite3.Connection, source: str) -> None:
    for sql in INDEXES.get(source, []):
        con.execute(sql)
    con.execute("ANALYZE")
    con.commit()
