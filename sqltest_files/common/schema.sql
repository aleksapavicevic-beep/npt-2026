CREATE TABLE clan (
    cid INT PRIMARY KEY,
    ime VARCHAR(100) NOT NULL,
    starost INT,
    grad VARCHAR(100)
);

CREATE TABLE knjiga (
    kid INT PRIMARY KEY,
    naziv VARCHAR(200) NOT NULL,
    autor VARCHAR(150),
    godina_izlaska INT
);

CREATE TABLE primjerak (
    kid INT,
    broj INT,
    kategorija VARCHAR(50),
    PRIMARY KEY (kid, broj),
    FOREIGN KEY (kid) REFERENCES knjiga(kid)
);

CREATE TABLE biblioteka (
    bid INT PRIMARY KEY,
    adresa VARCHAR(200),
    grad VARCHAR(100)
);

CREATE TABLE iznajmljivanje (
    id INT PRIMARY KEY,
    cid INT,
    kid INT,
    broj INT,
    bid INT,
    trajanje INT,
    cijena DECIMAL(10,2),

    FOREIGN KEY (cid) REFERENCES clan(cid),
    FOREIGN KEY (kid, broj) REFERENCES primjerak(kid, broj),
    FOREIGN KEY (bid) REFERENCES biblioteka(bid)
);
