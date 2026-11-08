"""
Reference data shared by the Phase 3 generator and the Ripple Down Rules.

The same tables serve both directions on purpose. The generator uses them to
write an address, a vehicle or an offence the way a clerk at each agency would;
the RDR rules use them to read those variants back into one standard form. A
rule that knows "Ngr" is "Nagar" is only as good as the list of variants the
agencies actually produce, and here that list is written down once.

Everything is synthetic. Localities and PIN codes are real public place names
so that addresses look right; outlets, financers, insurers and handles are
invented, and no record describes a real person.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

# ----------------------------------------------------------------------
# States and the cities a vehicle registered there is likely to live in
# ----------------------------------------------------------------------
STATES: Dict[str, str] = {
    "DL": "Delhi", "HR": "Haryana", "UP": "Uttar Pradesh", "MH": "Maharashtra",
    "KA": "Karnataka", "RJ": "Rajasthan", "PB": "Punjab", "TN": "Tamil Nadu",
    "WB": "West Bengal", "GJ": "Gujarat", "HP": "Himachal Pradesh", "BH": "Bharat series",
}

# state code -> [(city, weight)]
STATE_CITIES: Dict[str, List[Tuple[str, float]]] = {
    "DL": [("New Delhi", 1.0)],
    "HR": [("Gurugram", 0.7), ("Faridabad", 0.3)],
    "UP": [("Noida", 0.4), ("Ghaziabad", 0.35), ("Lucknow", 0.25)],
    "MH": [("Mumbai", 0.75), ("Pune", 0.25)],
    "KA": [("Bengaluru", 1.0)],
    "RJ": [("Jaipur", 1.0)],
    "PB": [("Ludhiana", 0.6), ("Mohali", 0.4)],
    "TN": [("Chennai", 1.0)],
    "WB": [("Kolkata", 1.0)],
    "GJ": [("Ahmedabad", 1.0)],
    "HP": [("Shimla", 1.0)],
}

# city -> state name as written in a formal address
CITY_STATE: Dict[str, str] = {
    "New Delhi": "Delhi", "Gurugram": "Haryana", "Faridabad": "Haryana", "Noida": "Uttar Pradesh",
    "Ghaziabad": "Uttar Pradesh", "Lucknow": "Uttar Pradesh", "Mumbai": "Maharashtra",
    "Pune": "Maharashtra", "Bengaluru": "Karnataka", "Jaipur": "Rajasthan", "Ludhiana": "Punjab",
    "Mohali": "Punjab", "Chennai": "Tamil Nadu", "Kolkata": "West Bengal",
    "Ahmedabad": "Gujarat", "Shimla": "Himachal Pradesh",
}

# Old or informal names of a city that clerks, complainants and reporters use.
CITY_ALIASES: Dict[str, Tuple[str, ...]] = {
    "New Delhi": ("Delhi", "N Delhi", "N. Delhi", "ND", "NCT of Delhi"),
    "Gurugram": ("Gurgaon", "Ggn", "GGN"),
    "Bengaluru": ("Bangalore", "Blr", "BLR", "Bengalooru"),
    "Mumbai": ("Bombay", "Mum", "Greater Mumbai"),
    "Chennai": ("Madras", "Chn"),
    "Kolkata": ("Calcutta", "Kol"),
    "Noida": ("NOIDA", "Gautam Buddh Nagar", "G B Nagar"),
    "Mohali": ("SAS Nagar", "S.A.S. Nagar"),
    "Ahmedabad": ("Amdavad", "Ahd"),
    "Faridabad": ("Fbd",),
    "Ghaziabad": ("Gzb", "GZB"),
    "Lucknow": ("Lko",),
    "Pune": ("Poona",),
    "Jaipur": ("Jpr",),
    "Ludhiana": ("Ldh",),
    "Shimla": ("Simla",),
}

# ----------------------------------------------------------------------
# Localities: (name, PIN, RTO zone for Delhi or None, landmarks, roads)
# ----------------------------------------------------------------------
Locality = Tuple[str, str, object, Tuple[str, ...], Tuple[str, ...]]

LOCALITIES: Dict[str, List[Locality]] = {
    "New Delhi": [
        ("Lajpat Nagar II", "110024", 3, ("Central Market", "Lajpat Nagar Metro Station", "Gurudwara"), ("Ring Road", "Feroze Gandhi Road")),
        ("Saket", "110017", 3, ("Select Citywalk", "Saket Metro Station", "Max Hospital"), ("Press Enclave Marg", "Mehrauli-Badarpur Road")),
        ("Malviya Nagar", "110017", 3, ("Shivalik Road market", "Malviya Nagar Metro Station"), ("Shivalik Road", "Aurobindo Marg")),
        ("Hauz Khas", "110016", 3, ("Hauz Khas Village", "Deer Park", "IIT Gate"), ("Aurobindo Marg", "Outer Ring Road")),
        ("Greater Kailash I", "110048", 3, ("M Block Market", "Kailash Colony Metro Station"), ("Lala Lajpat Rai Marg",)),
        ("Vasant Kunj", "110070", 12, ("Ambience Mall", "Fortis Hospital"), ("Nelson Mandela Marg",)),
        ("Dwarka Sector 10", "110075", 9, ("Dwarka Sector 10 Metro Station", "Ramphal Chowk"), ("Sector 10 Road", "Dwarka Link Road")),
        ("Janakpuri", "110058", 4, ("District Centre", "Janakpuri West Metro Station"), ("Pankha Road", "Outer Ring Road")),
        ("Rajouri Garden", "110027", 10, ("Main Market", "Rajouri Garden Metro Station"), ("Najafgarh Road", "Ring Road")),
        ("Karol Bagh", "110005", 1, ("Ajmal Khan Road market", "Karol Bagh Metro Station"), ("Pusa Road", "Arya Samaj Road")),
        ("Rohini Sector 7", "110085", 11, ("Rohini East Metro Station", "Japanese Park"), ("Outer Ring Road", "Sector 7 Road")),
        ("Pitampura", "110034", 11, ("TV Tower", "Netaji Subhash Place"), ("Ring Road", "Road No. 41")),
        ("Model Town", "110009", 1, ("Model Town Metro Station", "Bara Bagh"), ("GTK Road", "Mall Road")),
        ("Mayur Vihar Phase 1", "110091", 7, ("Mayur Vihar Metro Station", "Pocket 1 Market"), ("NH-24", "Noida Link Road")),
        ("Laxmi Nagar", "110092", 7, ("Laxmi Nagar Metro Station", "V3S Mall"), ("Vikas Marg", "Shakarpur Road")),
        ("Preet Vihar", "110092", 7, ("Preet Vihar Metro Station", "Community Centre"), ("Vikas Marg",)),
        ("Shahdara", "110032", 13, ("Shahdara Metro Station", "Jhilmil Colony"), ("GT Road", "Loni Road")),
        ("Connaught Place", "110001", 1, ("Central Park", "Rajiv Chowk Metro Station", "Palika Bazaar"), ("Outer Circle", "Barakhamba Road")),
        ("Mayapuri", "110064", 4, ("Mayapuri Industrial Area", "Mayapuri Metro Station"), ("Ring Road", "Outer Ring Road")),
        ("Sarai Kale Khan", "110013", 6, ("ISBT Sarai Kale Khan", "Millennium Park"), ("Ring Road", "DND Flyway approach")),
        ("Okhla Phase II", "110020", 6, ("Okhla Industrial Area", "Crown Plaza"), ("Ma Anandmayee Marg",)),
        ("Patel Nagar", "110008", 2, ("Patel Nagar Metro Station", "South Patel Nagar Market"), ("Patel Road",)),
    ],
    "Gurugram": [
        ("DLF Phase 2", "122002", None, ("Cyber Hub", "MG Road Metro Station"), ("MG Road", "NH-48")),
        ("Sector 14", "122001", None, ("Sector 14 Market", "Old Delhi Road"), ("Old Delhi Gurgaon Road",)),
        ("Sohna Road", "122018", None, ("Omaxe Mall", "Subhash Chowk"), ("Sohna Road",)),
        ("Sector 56", "122011", None, ("Sector 56 Rapid Metro", "Golf Course Extension"), ("Golf Course Extension Road",)),
        ("Palam Vihar", "122017", None, ("Palam Vihar Club", "Carterpuri"), ("Dwarka Expressway",)),
        ("Sector 29", "122009", None, ("Leisure Valley", "Kingdom of Dreams"), ("NH-48", "Sector 29 Road")),
    ],
    "Faridabad": [
        ("Sector 15", "121007", None, ("Town Park", "Sector 15 Market"), ("Mathura Road",)),
        ("NIT 5", "121001", None, ("NIT Market", "Neelam Chowk"), ("Neelam Bata Road",)),
    ],
    "Noida": [
        ("Sector 62", "201309", None, ("Fortis Hospital", "Sector 62 Metro Station"), ("NH-24", "Sector 62 Road")),
        ("Sector 18", "201301", None, ("Atta Market", "Great India Place"), ("Sector 18 Road",)),
        ("Sector 50", "201301", None, ("Sector 50 Market",), ("Sector 50 Road",)),
        ("Sector 137", "201305", None, ("Sector 137 Metro Station",), ("Noida Expressway",)),
    ],
    "Ghaziabad": [
        ("Indirapuram", "201014", None, ("Shipra Mall", "Habitat Centre"), ("NH-24", "Indirapuram Road")),
        ("Vaishali", "201010", None, ("Vaishali Metro Station", "Mahagun Metro Mall"), ("Ambedkar Road",)),
        ("Raj Nagar", "201002", None, ("RDC Raj Nagar",), ("Delhi-Meerut Road",)),
    ],
    "Lucknow": [
        ("Gomti Nagar", "226010", None, ("Ambedkar Park", "Phoenix Palassio"), ("Shaheed Path",)),
        ("Hazratganj", "226001", None, ("Hazratganj Market", "GPO"), ("MG Marg",)),
        ("Aliganj", "226024", None, ("Kapoorthala", "Purania Chowk"), ("Kursi Road",)),
    ],
    "Mumbai": [
        ("Andheri East", "400069", None, ("Andheri Station", "Chakala Metro"), ("Western Express Highway", "Andheri-Kurla Road")),
        ("Andheri West", "400058", None, ("Lokhandwala Market", "Infiniti Mall"), ("SV Road", "Link Road")),
        ("Bandra West", "400050", None, ("Linking Road market", "Bandstand"), ("Hill Road", "Linking Road")),
        ("Powai", "400076", None, ("Hiranandani Gardens", "Powai Lake"), ("JVLR", "Central Avenue")),
        ("Goregaon East", "400063", None, ("Oberoi Mall", "Film City Gate"), ("Western Express Highway",)),
        ("Borivali West", "400092", None, ("Borivali Station", "Gorai Road"), ("SV Road", "LT Road")),
    ],
    "Pune": [
        ("Kothrud", "411038", None, ("Karishma Society", "Dahanukar Colony"), ("Karve Road", "Paud Road")),
        ("Hinjewadi", "411057", None, ("Rajiv Gandhi Infotech Park", "Shivaji Chowk"), ("Hinjewadi Road",)),
    ],
    "Bengaluru": [
        ("Koramangala", "560034", None, ("Forum Mall", "Sony World Signal"), ("80 Feet Road", "Hosur Road")),
        ("Indiranagar", "560038", None, ("100 Feet Road", "Indiranagar Metro Station"), ("CMH Road", "Old Airport Road")),
        ("Whitefield", "560066", None, ("ITPL", "Phoenix Marketcity"), ("Whitefield Main Road",)),
        ("Electronic City Phase 1", "560100", None, ("Infosys Gate", "Electronic City Toll"), ("Hosur Road", "Elevated Expressway")),
        ("Jayanagar 4th Block", "560041", None, ("Jayanagar Shopping Complex",), ("11th Main Road",)),
        ("HSR Layout", "560102", None, ("HSR BDA Complex", "Agara Lake"), ("27th Main Road", "Outer Ring Road")),
    ],
    "Jaipur": [
        ("Malviya Nagar", "302017", None, ("World Trade Park", "Gaurav Tower"), ("JLN Marg",)),
        ("Vaishali Nagar", "302021", None, ("Amrapali Circle", "Vaishali Nagar Market"), ("Queens Road", "Ajmer Road")),
        ("Mansarovar", "302020", None, ("Mansarovar Metro Station", "City Park"), ("New Sanganer Road",)),
        ("C-Scheme", "302001", None, ("Statue Circle", "SMS Stadium"), ("Prithviraj Road", "Bhagwan Das Road")),
    ],
    "Ludhiana": [
        ("Sarabha Nagar", "141001", None, ("Sarabha Nagar Market",), ("Ferozepur Road",)),
        ("Model Town", "141002", None, ("Model Town Extension Market",), ("Gill Road",)),
    ],
    "Mohali": [
        ("Phase 7", "160062", None, ("Phase 7 Market", "PCA Stadium"), ("Airport Road",)),
        ("Sector 70", "160071", None, ("Sector 70 Market",), ("Airport Road",)),
    ],
    "Chennai": [
        ("T. Nagar", "600017", None, ("Pondy Bazaar", "Panagal Park"), ("Usman Road", "GN Chetty Road")),
        ("Adyar", "600020", None, ("Adyar Depot", "Gandhi Nagar"), ("LB Road", "Sardar Patel Road")),
        ("Anna Nagar", "600040", None, ("Anna Nagar Tower Park", "VR Mall"), ("2nd Avenue",)),
        ("Velachery", "600042", None, ("Phoenix Marketcity", "Velachery MRTS"), ("Velachery Main Road",)),
    ],
    "Kolkata": [
        ("Salt Lake Sector V", "700091", None, ("College More", "Wipro More"), ("Salt Lake Bypass",)),
        ("Park Street", "700016", None, ("Park Street Metro", "Oxford Bookstore"), ("Park Street", "AJC Bose Road")),
        ("Behala", "700034", None, ("Behala Chowrasta", "Sakher Bazar"), ("Diamond Harbour Road",)),
        ("Ballygunge", "700019", None, ("Gariahat Market", "Ballygunge Phari"), ("Gariahat Road",)),
    ],
    "Ahmedabad": [
        ("Navrangpura", "380009", None, ("CG Road", "Gujarat University"), ("CG Road",)),
        ("Satellite", "380015", None, ("Iscon Cross Road", "Shivranjani"), ("132 Feet Ring Road",)),
        ("Maninagar", "380008", None, ("Kankaria Lake", "Maninagar Station"), ("Jawahar Chowk Road",)),
        ("Bopal", "380058", None, ("Bopal Cross Road",), ("SP Ring Road",)),
    ],
    "Shimla": [
        ("Sanjauli", "171006", None, ("Sanjauli Chowk",), ("Dhalli Road",)),
        ("Lakkar Bazar", "171001", None, ("Lakkar Bazar", "Ridge"), ("Cart Road",)),
    ],
}

# Delhi's RTO zones, by the district number on the plate (public office names).
DELHI_RTO = {
    1: "Mall Road", 2: "IP Estate", 3: "Sheikh Sarai", 4: "Janakpuri", 5: "Loni Road",
    6: "Sarai Kale Khan", 7: "Mayur Vihar", 8: "Wazirpur", 9: "Dwarka", 10: "Raja Garden",
    11: "Rohini", 12: "Vasant Vihar", 13: "Surajmal Vihar",
}

HOUSING = ("H.No.", "Flat", "Plot", "House No.")
BLOCK_LETTERS = "ABCDEFGHJKLMN"
SOCIETIES = ("Shanti Kunj Apartments", "Green Valley Society", "Sunrise Residency",
             "Lotus Enclave", "Kailash Apartments", "Gulmohar Residency", "Silver Oak Society",
             "Royal Heights", "Ashirwad Apartments", "Panchsheel Towers")

# ----------------------------------------------------------------------
# Abbreviations: (standard word, variants). Used both ways: the generator
# picks a variant, the RDR standardiser maps every variant back.
# ----------------------------------------------------------------------
ABBREVIATIONS: List[Tuple[str, Tuple[str, ...]]] = [
    ("House No", ("H.No.", "H. No.", "H No", "HNo", "#", "House No.")),
    ("Flat", ("Flt", "Flat No.", "F.No.")),
    ("Plot", ("Plt", "Plot No.")),
    ("Block", ("Blk", "Blk.", "Bl.")),
    ("Sector", ("Sec", "Sec.", "Sect", "Sctr")),
    ("Phase", ("Ph", "Ph.", "Phs")),
    ("Nagar", ("Ngr", "Ngr.", "Nagr")),
    ("Road", ("Rd", "Rd.")),
    ("Street", ("St", "St.")),
    ("Marg", ("Mg", "Mg.")),
    ("Colony", ("Col", "Col.", "Colny")),
    ("Enclave", ("Encl", "Enc.")),
    ("Extension", ("Extn", "Ext.")),
    ("Apartments", ("Apts", "Apt.", "Aptt")),
    ("Society", ("Soc", "Soc.")),
    ("Market", ("Mkt", "Mkt.")),
    ("Station", ("Stn", "Stn.")),
    ("Near", ("Nr", "Nr.", "near")),
    ("Opposite", ("Opp", "Opp.", "opposite")),
    ("Behind", ("Bhd", "Behind")),
    ("Village", ("Vill", "Vill.", "Vlg")),
    ("Main", ("Mn",)),
    ("Layout", ("Lyt",)),
    ("Chowk", ("Chk",)),
    ("Metro Station", ("Metro Stn", "Metro")),
]

ROMAN = {"I": "1", "II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6"}

# ----------------------------------------------------------------------
# Names. A small pool, so the expansion does not depend on the Faker
# version installed (Faker's output changes between releases).
# ----------------------------------------------------------------------
FIRST_MALE = (
    "Aarav", "Vihaan", "Aditya", "Arjun", "Rohan", "Rahul", "Amit", "Sanjay", "Vikram", "Karan",
    "Manish", "Rajesh", "Suresh", "Mahesh", "Deepak", "Anil", "Sunil", "Vivek", "Nikhil", "Harsh",
    "Ishaan", "Kabir", "Dhruv", "Yash", "Aryan", "Pranav", "Siddharth", "Abhishek", "Gaurav",
    "Naveen", "Ravi", "Ramesh", "Prakash", "Ajay", "Vijay", "Mohit", "Rakesh", "Ashok", "Imran",
    "Farhan", "Mohammad", "Arif", "Harpreet", "Gurpreet", "Jaspreet", "Sandeep", "Kunal",
    "Varun", "Tarun", "Akash", "Mukesh", "Dinesh", "Pankaj", "Santosh", "Venkatesh", "Karthik",
    "Srinivas", "Arun", "Ganesh", "Joseph", "Thomas", "Anthony", "Sourav", "Subhash", "Debashish",
)
FIRST_FEMALE = (
    "Priya", "Ananya", "Diya", "Saanvi", "Aditi", "Neha", "Pooja", "Sunita", "Anita", "Kavita",
    "Meena", "Rekha", "Shalini", "Swati", "Nisha", "Ritu", "Sneha", "Isha", "Kriti", "Riya",
    "Ishita", "Tanvi", "Megha", "Divya", "Lakshmi", "Geeta", "Seema", "Asha", "Farah", "Ayesha",
    "Simran", "Harleen", "Manpreet", "Jyoti", "Shreya", "Pallavi", "Deepa", "Radha", "Uma",
    "Bhavna", "Kiran", "Sarita", "Anjali", "Nandini", "Revathi", "Priyanka", "Mary", "Sarah",
)
SURNAMES = (
    "Sharma", "Verma", "Gupta", "Singh", "Kumar", "Chaudhry", "Agarwal", "Bansal", "Mehta", "Shah",
    "Patel", "Desai", "Joshi", "Kulkarni", "Deshpande", "Iyer", "Nair", "Menon", "Pillai", "Reddy",
    "Rao", "Naidu", "Das", "Ghosh", "Banerjee", "Chatterjee", "Mukherjee", "Bose", "Sen", "Dutta",
    "Khan", "Ahmed", "Qureshi", "Siddiqui", "Ansari", "Gill", "Sandhu", "Dhillon", "Grewal",
    "Malhotra", "Kapoor", "Khanna", "Arora", "Bhatia", "Sethi", "Chopra", "Saxena", "Srivastava",
    "Mishra", "Tiwari", "Pandey", "Dubey", "Yadav", "Jain", "Goyal", "Mittal", "Thakur", "Rathore",
    "Chauhan", "Rajput", "Fernandes", "D'Souza", "Thomas", "Mathew", "Varghese", "Krishnan",
)

# Transliteration variants an Indian name takes across clerks. Each pair is
# tried both ways, on whole tokens first and then inside tokens.
NAME_SPELLINGS: List[Tuple[str, str]] = [
    ("Chaudhry", "Chaudhary"), ("Chaudhry", "Choudhary"), ("Mohammad", "Mohd."), ("Mohammad", "Md."),
    ("Kumar", "Kr."), ("Srivastava", "Shrivastava"), ("Agarwal", "Aggarwal"), ("Banerjee", "Banerji"),
    ("Mukherjee", "Mukerji"), ("Chatterjee", "Chatterji"), ("Venkatesh", "Venkatesan"),
    ("Lakshmi", "Laxmi"), ("Harpreet", "Harprit"), ("Jaspreet", "Jasprit"), ("Siddharth", "Sidharth"),
    ("Vihaan", "Vihan"), ("Aarav", "Arav"), ("Ishaan", "Ishan"), ("Pooja", "Puja"), ("Deepak", "Dipak"),
    ("Sneha", "Sneh"), ("Varghese", "Verghese"), ("D'Souza", "Dsouza"), ("Qureshi", "Kureshi"),
]

# ----------------------------------------------------------------------
# Police
# ----------------------------------------------------------------------
IO_RANKS = ("SI", "ASI", "HC", "Inspector")
# Act sections for the offences in our FIRs. The Bharatiya Nyaya Sanhita
# replaced the Indian Penal Code for offences from 1 July 2024.
SECTIONS = {
    "theft": ("379 IPC", "303(2) BNS"),
    "rash_driving_hurt": ("279/337 IPC", "281/125(a) BNS"),
    "rash_driving_grievous": ("279/338 IPC", "281/125(b) BNS"),
    "rash_driving_death": ("279/304A IPC", "281/106(1) BNS"),
}
BNS_FROM = "2024-07-01"

# Traffic offences: code, description, Motor Vehicles Act section, fine (Rs),
# body types it applies to (None = all), whether a roadside camera detects it.
OFFENCES: List[Tuple[str, str, str, int, object, bool]] = [
    ("OVS-LMV", "Over-speeding (light motor vehicle)", "183(1)(i)", 2000, ("Hatchback", "Sedan", "SUV", "Motorcycle"), True),
    ("OVS-MHV", "Over-speeding (medium/heavy vehicle)", "183(1)(ii)", 4000, ("Goods carrier", "Bus"), True),
    ("RLJ", "Red light jumping", "184", 5000, None, True),
    ("SLV", "Stop line violation", "177", 500, None, True),
    ("NHM", "Riding without helmet", "194D", 1000, ("Motorcycle",), False),
    ("NSB", "Driving without seat belt", "194B", 1000, ("Hatchback", "Sedan", "SUV", "Goods carrier", "Bus"), False),
    ("MOB", "Using mobile phone while driving", "184", 5000, None, False),
    ("WSD", "Driving on the wrong side", "184", 5000, None, True),
    ("NOINS", "Driving without valid insurance", "196", 2000, None, False),
    ("NOPUC", "Driving without valid PUC certificate", "190(2)", 10000, None, False),
    ("PRK", "Improper or obstructive parking", "177/122", 500, None, False),
    ("TRP", "Triple riding on a two-wheeler", "194C", 1000, ("Motorcycle",), False),
    ("OVL", "Overloading of goods vehicle", "194(1)", 20000, ("Goods carrier",), False),
    ("HRN", "Use of pressure horn", "194F", 1000, None, False),
]
CHALLAN_STATES = ("Pending", "Paid", "Sent to virtual court", "Disposed by court", "Cancelled")

# ----------------------------------------------------------------------
# Camera network: gantry metadata for the gantries of the Part B build
# ----------------------------------------------------------------------
# gantry name -> (code, road, city, speed limit km/h, lanes, nearest locality)
GANTRY_META: Dict[str, Tuple[str, str, str, int, int, str]] = {
    "NH-48 Gurugram toll plaza": ("G01", "NH-48", "Gurugram", 80, 6, "Sector 29"),
    "Ring Road Lajpat Nagar gantry": ("G02", "Ring Road", "New Delhi", 60, 4, "Lajpat Nagar II"),
    "Outer Ring Road Mayapuri": ("G03", "Outer Ring Road", "New Delhi", 60, 4, "Mayapuri"),
    "NH-24 Ghaziabad border": ("G04", "NH-24", "Ghaziabad", 70, 6, "Indirapuram"),
    "DND Flyway Sector 15": ("G05", "DND Flyway", "Noida", 70, 4, "Sector 18"),
    "Airport Express T3 approach": ("G06", "Airport Road", "New Delhi", 60, 4, "Vasant Kunj"),
    "Yamuna Expressway km 42": ("G07", "Yamuna Expressway", "Noida", 100, 6, "Sector 137"),
    "Noida Sector 62 junction": ("G08", "NH-24", "Noida", 50, 4, "Sector 62"),
    "Mumbai WEH Andheri": ("G09", "Western Express Highway", "Mumbai", 70, 6, "Andheri East"),
    "Bengaluru Electronic City": ("G10", "Elevated Expressway", "Bengaluru", 80, 4, "Electronic City Phase 1"),
    "Jaipur Ajmer Road": ("G11", "Ajmer Road", "Jaipur", 70, 4, "Vaishali Nagar"),
}
CAMERA_MODELS = ("Vidar ANPR-4K", "Netra LPR-2", "Drishti AX-300")

# ----------------------------------------------------------------------
# RTO, insurance, MoT
# ----------------------------------------------------------------------
FINANCERS = (
    ("FIN01", "Bharat Auto Finance", "New Delhi"), ("FIN02", "Sahyog Motor Credit", "Gurugram"),
    ("FIN03", "Lakshmi Vehicle Finance", "Chennai"), ("FIN04", "Indus Valley Bank", "Mumbai"),
    ("FIN05", "Metro Co-operative Bank", "New Delhi"), ("FIN06", "Pragati Finserv", "Bengaluru"),
    ("FIN07", "Uday Motor Loans", "Jaipur"),
)
TRANSFER_REASONS = (("Sale", 0.86), ("Succession (death of owner)", 0.06),
                    ("Transfer within family", 0.06), ("Auction", 0.02))

# Approximate ex-showroom price in Rs lakh, for the insured value (IDV).
PRICE_LAKH = {
    "Swift": 6.5, "Baleno": 7.0, "Dzire": 7.0, "WagonR": 5.5, "Alto K10": 4.0, "Brezza": 9.5,
    "Ertiga": 10.0, "Grand i10 Nios": 6.0, "i20": 8.0, "Verna": 12.0, "Creta": 13.0, "Venue": 9.0,
    "Tiago": 5.5, "Tigor": 6.5, "Altroz": 7.5, "Nexon": 9.5, "Punch": 7.0, "Harrier": 18.0,
    "XUV700": 18.0, "Scorpio-N": 17.0, "Thar": 14.0, "Bolero": 9.5, "City": 13.0, "Amaze": 7.5,
    "Innova Crysta": 21.0, "Fortuner": 38.0, "Glanza": 7.5, "Seltos": 13.0, "Sonet": 9.0,
    "Splendor Plus": 0.75, "Activa 6G": 0.8, "Shine": 0.85, "Jupiter": 0.8, "Pulsar 150": 1.2,
    "Classic 350": 2.0, "Ace Gold": 5.5, "Bolero Pik-Up": 9.0, "Dost": 8.0, "Starbus": 25.0,
    "Viking": 28.0, "Skyline Pro": 22.0,
}
# Engine displacement (cc) and seating, by model.
ENGINE_CC = {
    "Swift": 1197, "Baleno": 1197, "Dzire": 1197, "WagonR": 998, "Alto K10": 998, "Brezza": 1462,
    "Ertiga": 1462, "Grand i10 Nios": 1197, "i20": 1197, "Verna": 1497, "Creta": 1497,
    "Venue": 1197, "Tiago": 1199, "Tigor": 1199, "Altroz": 1199, "Nexon": 1199, "Punch": 1199,
    "Harrier": 1956, "XUV700": 1997, "Scorpio-N": 2184, "Thar": 2184, "Bolero": 1493,
    "City": 1498, "Amaze": 1199, "Innova Crysta": 2393, "Fortuner": 2755, "Glanza": 1197,
    "Seltos": 1497, "Sonet": 1197, "Splendor Plus": 97, "Activa 6G": 109, "Shine": 124,
    "Jupiter": 110, "Pulsar 150": 149, "Classic 350": 349, "Ace Gold": 694, "Bolero Pik-Up": 2523,
    "Dost": 1478, "Starbus": 3783, "Viking": 5660, "Skyline Pro": 3298,
}
SEATING = {"Hatchback": 5, "Sedan": 5, "SUV": 7, "Motorcycle": 2, "Goods carrier": 2, "Bus": 40}
# Third-party premium (Rs) by engine size, two-wheelers and cars (IRDAI-style tariff).
TP_PREMIUM = [((0, 75), 538), ((75, 150), 714), ((150, 350), 1366), ((350, 1000), 2094),
              ((1000, 1500), 3416), ((1500, 99999), 7897)]

SURVEYOR_FIRMS = ("Surveyor & Loss Assessor", "Loss Assessor")
PAY_MODES = (("UPI", 0.42), ("Card", 0.22), ("Net banking", 0.2), ("Cheque", 0.1), ("Cash", 0.06))
LOSS_TYPES_OD = (("Own damage - collision", 0.55), ("Own damage - flood", 0.12),
                 ("Glass breakage", 0.15), ("Fire", 0.03), ("Vandalism", 0.15))

TEST_CENTRE_KINDS = ("PUC centre", "Automated Testing Station")
PUC_DEFECTS = [
    ("PUC-CO", "CO above the limit ({value}% against 0.5%)", "Major"),
    ("PUC-HC", "HC above the limit ({value} ppm against 750 ppm)", "Major"),
    ("PUC-SMK", "Smoke density above the limit ({value} HSU against 65 HSU)", "Major"),
    ("PUC-LMB", "Lambda outside 0.97-1.03 ({value})", "Minor"),
]
FITNESS_DEFECTS = [
    ("FIT-BRK", "Service brake efficiency below 50%", "Major"),
    ("FIT-TYR", "Tyre tread depth below 1.6 mm", "Major"),
    ("FIT-SLD", "Speed limiting device not working", "Major"),
    ("FIT-LMP", "Headlamp beam misaligned", "Minor"),
    ("FIT-RFT", "Retro-reflective tape missing", "Minor"),
    ("FIT-VLT", "GPS tracking device not reporting", "Minor"),
    ("FIT-WPR", "Wiper blades worn", "Minor"),
]

# ----------------------------------------------------------------------
# The web: invented outlets and handles
# ----------------------------------------------------------------------
OUTLETS = (
    ("OUT01", "The Metro Chronicle", "news", "New Delhi"),
    ("OUT02", "NCR Pulse", "news", "Gurugram"),
    ("OUT03", "Highway Herald", "news", "Noida"),
    ("OUT04", "City Beat Daily", "news", "Mumbai"),
    ("OUT05", "Garden City Ledger", "news", "Bengaluru"),
    ("OUT06", "Pink City Post", "news", "Jaipur"),
    ("OUT07", "Chirp", "social", None),
    ("OUT08", "Neighbourhood Circles", "social", None),
)
HANDLES = ("@ncr_commuter", "@delhi_drives", "@roadwatch_blr", "@gurgaon_wheels", "@mumbai_lanes",
           "@pinkcity_rider", "@noida_daily", "@metro_traffic_cell", "@safe_roads_now",
           "@citizen_reporter", "@car_owner_club", "@two_wheeler_tales")

# ----------------------------------------------------------------------
# Words the question parser and the document extractor recognise
# ----------------------------------------------------------------------
# intent -> trigger words (lower case; a phrase may contain spaces)
INTENT_WORDS: Dict[str, Tuple[str, ...]] = {
    "theft": ("stolen", "theft", "thefts", "stole", "steal", "missing", "lifted", "chori", "reported stolen"),
    "accident": ("accident", "accidents", "crash", "crashed", "collision", "collided", "hit", "rammed",
                 "injured", "hit and run", "mishap"),
    "challan": ("challan", "challans", "chalan", "chalaan", "chalaans", "e-challan", "echallan", "fine",
                "fines", "ticket", "tickets", "penalty", "violation", "violations", "overspeeding",
                "over-speeding", "red light"),
    "claim": ("claim", "claims", "surveyor", "survey", "repudiated", "settlement", "payout"),
    "insurance": ("insurance", "insured", "uninsured", "policy", "policies", "cover", "lapsed", "premium"),
    "sighting": ("seen", "spotted", "sighted", "sighting", "sightings", "camera", "cameras", "gantry",
                 "anpr", "crossed", "passed", "movement", "movements", "where"),
    "inspection": ("puc", "pollution", "fitness", "inspection", "inspections", "certificate", "emission"),
    "ownership": ("owner", "owners", "owned", "owns", "belongs", "registered to", "previous owner",
                  "transfer", "transferred", "sold", "bought", "ownership"),
    "loan": ("hypothecation", "hypothecated", "loan", "financed", "financer", "bank loan"),
    "recovery": ("recovered", "recovery", "found", "traced"),
    "scrap": ("scrapped", "scrap", "shredded", "deregistered", "cancelled registration"),
    "news": ("news", "reported in", "posted", "post", "tweet", "social media", "article"),
}
STATUS_WORDS: Dict[str, Tuple[str, ...]] = {
    "pending": ("pending", "unpaid", "due", "outstanding", "not paid"),
    "paid": ("paid", "cleared"),
    "settled": ("settled",),
    "repudiated": ("repudiated", "rejected", "denied"),
    "active": ("active", "valid", "current"),
    "expired": ("expired", "lapsed", "invalid"),
}
# colloquial model names -> catalogue model
MODEL_ALIASES: Dict[str, str] = {
    "swift": "Swift", "swift dzire": "Dzire", "dzire": "Dzire", "baleno": "Baleno", "wagon r": "WagonR",
    "wagonr": "WagonR", "alto": "Alto K10", "alto k10": "Alto K10", "brezza": "Brezza",
    "vitara brezza": "Brezza", "ertiga": "Ertiga", "i10": "Grand i10 Nios", "grand i10": "Grand i10 Nios",
    "nios": "Grand i10 Nios", "i20": "i20", "verna": "Verna", "creta": "Creta", "venue": "Venue",
    "tiago": "Tiago", "tigor": "Tigor", "altroz": "Altroz", "nexon": "Nexon", "punch": "Punch",
    "harrier": "Harrier", "xuv700": "XUV700", "xuv 700": "XUV700", "scorpio": "Scorpio-N",
    "scorpio-n": "Scorpio-N", "scorpio n": "Scorpio-N", "thar": "Thar", "bolero": "Bolero",
    "city": "City", "honda city": "City", "amaze": "Amaze", "innova": "Innova Crysta",
    "innova crysta": "Innova Crysta", "crysta": "Innova Crysta", "fortuner": "Fortuner",
    "glanza": "Glanza", "seltos": "Seltos", "sonet": "Sonet", "splendor": "Splendor Plus",
    "splendor plus": "Splendor Plus", "activa": "Activa 6G", "activa 6g": "Activa 6G",
    "shine": "Shine", "jupiter": "Jupiter", "pulsar": "Pulsar 150", "pulsar 150": "Pulsar 150",
    "bullet": "Classic 350", "classic 350": "Classic 350", "classic": "Classic 350",
    "ace": "Ace Gold", "chhota hathi": "Ace Gold", "tata ace": "Ace Gold", "pik-up": "Bolero Pik-Up",
    "pickup": "Bolero Pik-Up", "bolero pik-up": "Bolero Pik-Up", "dost": "Dost", "starbus": "Starbus",
    "viking": "Viking", "skyline": "Skyline Pro", "skyline pro": "Skyline Pro",
}
BODY_WORDS: Dict[str, str] = {
    "car": None, "cars": None, "vehicle": None, "vehicles": None, "gaadi": None,
    "bike": "Motorcycle", "bikes": "Motorcycle", "motorcycle": "Motorcycle", "scooter": "Motorcycle",
    "scooty": "Motorcycle", "two-wheeler": "Motorcycle", "two wheeler": "Motorcycle",
    "suv": "SUV", "suvs": "SUV", "hatchback": "Hatchback", "sedan": "Sedan",
    "truck": "Goods carrier", "tempo": "Goods carrier", "goods carrier": "Goods carrier",
    "bus": "Bus", "buses": "Bus",
}
MONTHS = {m: i for i, m in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"), start=1)}
MONTHS.update({m[:3]: i for m, i in list(MONTHS.items())})
MONTHS["sept"] = 9


def all_localities():
    """(city, locality) pairs, longest names first so 'Model Town' beats 'Town'."""
    pairs = [(city, loc[0]) for city, locs in LOCALITIES.items() for loc in locs]
    return sorted(pairs, key=lambda p: -len(p[1]))


def locality_entry(city: str, name: str):
    for loc in LOCALITIES.get(city, []):
        if loc[0] == name:
            return loc
    return None


def tp_premium(cc: int) -> int:
    for (lo, hi), amount in TP_PREMIUM:
        if lo <= cc < hi:
            return amount
    return TP_PREMIUM[-1][1]
