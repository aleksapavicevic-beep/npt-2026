INSERT INTO clan (cid, ime, starost, grad) VALUES
(1, 'Marko Markovic', 22, 'Podgorica'),
(2, 'Ana Ivanovic', 25, 'Niksic'),
(3, 'Petar Petrovic', 30, 'Bar'),
(4, 'Jelena Jovanovic', 19, 'Budva'),
(5, 'Nikola Nikolic', 27, 'Cetinje');

INSERT INTO knjiga (kid, naziv, autor, godina_izlaska) VALUES
(101, 'Na Drini Cuprija', 'Ivo Andric', 1945),
(102, 'Prokleta Avlija', 'Ivo Andric', 1954),
(103, 'Mali Princ', 'Antoine de Saint-Exupery', 1943),
(104, 'Zlocin i Kazna', 'Fjodor Dostojevski', 1866),
(105, 'Tvrdjava', 'Mesa Selimovic', 1970);

INSERT INTO primjerak (kid, broj, kategorija) VALUES
(101, 1, 'Roman'),
(101, 2, 'Roman'),
(102, 1, 'Drama'),
(103, 1, 'Djecija'),
(104, 1, 'Klasik'),
(104, 2, 'Klasik'),
(105, 1, 'Roman');

INSERT INTO biblioteka (bid, adresa, grad) VALUES
(1, 'Bulevar Svetog Petra 10', 'Podgorica'),
(2, 'Njegoseva 15', 'Niksic'),
(3, 'Jadranska 8', 'Budva');

INSERT INTO iznajmljivanje
(id, cid, kid, broj, bid, trajanje, cijena) VALUES
(1, 1, 101, 1, 1, 7, 3.50),
(2, 2, 103, 1, 2, 5, 2.00),
(3, 3, 104, 2, 1, 14, 5.00),
(4, 4, 105, 1, 3, 10, 4.00),
(5, 5, 102, 1, 2, 6, 2.50);
