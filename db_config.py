class DatabaseConfig:
    """Class to store and retrieve database credentials"""
    
    def __init__(self, username, password, host):
        """Initialize with username and password"""
        self.username = username
        self.password = password
        self.host = host
    
    def get_username(self):
        """Returns the database username"""
        return self.username
    
    def get_password(self):
        """Returns the database password"""
        return self.password
    
    def get_host(self):
        """Returns the database password"""
        return self.host
    
db = DatabaseConfig("", "", "") # replace with username, password, host in that order
