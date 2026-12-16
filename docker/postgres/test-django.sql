\getenv test_user MONOLITH_DB_USER
\getenv test_password MONOLITH_DB_PASSWORD
CREATE ROLE :"test_user" LOGIN CREATEDB PASSWORD :'test_password';
