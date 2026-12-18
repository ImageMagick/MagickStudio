use strict;
use warnings;

our $AllowPrivateURLs = 0;  # allow image/font URLs and FTP uploads to reach private, loopback, or link-local addresses
our $ContactInfo = 'magick-users@imagemagick.org';
our $Debug = undef;  # no debugging by default
our $DefaultFont = "sans-serif";
our $DocumentDirectory = '';  # relative to server root
our $DocumentRoot = '/var/www/html/MagickStudio';  # server root
our $ExampleImage = 'https://imagemagick.org/image/wizard.jpg';
our $ExpireCache = '+1h';  # when to expire browser cache
our $ExpireStampFile = '/dev/shm/magickstudio-expire.stamp';  # lets one worker per minute sweep expired files (must be writable by the FastCGI user)
our $ExpireThreshold = 8*3600;  # work files time to live
our $HashDigestSalt = '...';  # secret; keep out of version control
our $IconSize = '100x100>';
our $LoadAverageThreshold = 10.0;  # redirect service if load average exceeds threshold
our $MaxCommentLength = 16384;  # max comment length in bytes
our $MaxFetchImages = 64;  # max documents retrieved when uploading an HTTP directory
our $MaxFilesize = 8192;  # max file size in kilobytes
our $MaxImageArea = 16384;  # max image area in kilobytes (width*height)
our $MaxImageExtent = 16384;  # max image extent in kilobytes (width*height*frames)
our $MaxRequests = 200;  # recycle a FastCGI worker after this many requests (0 = never)
our $MaxWorkFiles = 4096;  # max number of work files
our $MinExpireAge = 7200;  # minimum expire age
our $RequestTimeout = 300;  # seconds before a runaway request terminates its worker (0 = never)
our $RedirectURL = "https://warrior.imagemagick.org/scripts/MagickStudio.cgi";
our $SponsorIcon = "networkredux.png";
our $SponsorURL = "http://www.networkredux.com/";
our $Timeout = 120;  # timeout value for uploading an image

#
# Per-IP sliding-window rate limiter across all FastCGI workers.
#
our $RateLimitWindow  = 60;  # seconds
our $RateLimitMaxHits = 30;  # max requests per IP per window
our $RateLimitShareFile = '/dev/shm/magickstudio-ratelimit.mmap';  # shared mmap cache (must be writable by the FastCGI user)
our $RateLimitLockFile = '/dev/shm/magickstudio-ratelimit.lock';  # serializes creation of the share file
our $RateLimitCacheSize = '8m';  # total cache size (~40k active IPs at 8m)
our $RateLimitPageSize = '64k';  # cache page size (each page has its own lock)
our $RateLimitIPv6Prefix = 64;  # IPv6 addresses are limited per prefix (bits, multiple of 8)
1;
